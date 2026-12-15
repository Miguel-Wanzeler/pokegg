"""Login + times salvos do PokeGG (SQLite local, fora do git).

Senha: Argon2id (argon2-cffi). Sessão: token opaco aleatório no cookie
(httpOnly + SameSite=Lax); no banco guarda só o HMAC-SHA256 do token, com
o segredo vindo de POKEGG_SESSION_SECRET. Sem o segredo, usa fallback de
desenvolvimento rotulado — em produção (POKEGG_ENV=production) o app
recusa subir sem segredo. Sem confirmação de e-mail nesta fase.
"""
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import sqlite3
import threading
import time
from pathlib import Path

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError

BASE = Path(__file__).parent
log = logging.getLogger("pokegg.auth")

COOKIE = "pokegg_sessao"
SESSAO_SEGUNDOS = 7 * 24 * 3600
MAX_TIMES_POR_USUARIO = 50
MAX_SESSOES_POR_USUARIO = 20
EMAIL_RE = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@"
                      r"[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+$")

_hasher = PasswordHasher()  # Argon2id, parâmetros padrão da lib
# Hash descartável para igualar o tempo de login de e-mail inexistente.
_HASH_FALSO = _hasher.hash(secrets.token_urlsafe(24))


def caminho_db():
    return Path(os.environ.get("POKEGG_DB_PATH", BASE / "data" / "pokegg.sqlite3"))


_avisou_sem_segredo = False


def eh_producao():
    """POKEGG_ENV=production ou Railway detectado (ver seguranca.py)."""
    return (os.environ.get("POKEGG_ENV") == "production"
            or bool(os.environ.get("RAILWAY_ENVIRONMENT")
                    or os.environ.get("RAILWAY_PUBLIC_DOMAIN")))


def _segredo():
    global _avisou_sem_segredo
    segredo = os.environ.get("POKEGG_SESSION_SECRET")
    if segredo:
        if eh_producao() and len(segredo) < 32:
            raise RuntimeError(
                "POKEGG_SESSION_SECRET curto demais para produção (mín. 32)")
        return segredo.encode()
    if eh_producao():
        raise RuntimeError("POKEGG_SESSION_SECRET é obrigatório em produção")
    if not _avisou_sem_segredo:
        _avisou_sem_segredo = True
        log.warning("POKEGG_SESSION_SECRET não definido: usando segredo de "
                    "DESENVOLVIMENTO. Defina a variável antes de publicar.")
    return b"dev-inseguro-trocar-em-producao"


# Em produção (incl. Railway detectado), sem segredo o app nem sobe —
# nunca roda com o segredo de desenvolvimento público no repo.
if eh_producao():
    _segredo()


def _hash_token(token):
    return hmac.new(_segredo(), token.encode(), hashlib.sha256).hexdigest()


_schema_pronto = set()
_schema_lock = threading.Lock()


def conectar():
    caminho = caminho_db()
    caminho.parent.mkdir(parents=True, exist_ok=True)
    # timeout/busy_timeout: escrita concorrente espera em vez de dar
    # "database is locked" (500) para o usuário.
    con = sqlite3.connect(caminho, timeout=5)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    con.execute("PRAGMA busy_timeout = 5000")
    chave = str(caminho.resolve())
    if chave in _schema_pronto:
        return con
    with _schema_lock:
        if chave in _schema_pronto:
            return con
        con.execute("PRAGMA journal_mode = WAL")
        con.execute("PRAGMA synchronous = NORMAL")
        _criar_schema(con)
        _schema_pronto.add(chave)
    return con


def _criar_schema(con):
    con.executescript("""
        CREATE TABLE IF NOT EXISTS usuarios (
            id INTEGER PRIMARY KEY,
            email TEXT NOT NULL UNIQUE,
            senha_hash TEXT NOT NULL,
            criado_em REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS sessoes (
            token_hash TEXT PRIMARY KEY,
            usuario_id INTEGER NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
            criado_em REAL NOT NULL,
            expira_em REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS times (
            id INTEGER PRIMARY KEY,
            usuario_id INTEGER NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
            nome TEXT NOT NULL,
            nomes TEXT NOT NULL,
            criado_em REAL NOT NULL,
            atualizado_em REAL NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_sessoes_usuario
            ON sessoes (usuario_id, expira_em);
        CREATE INDEX IF NOT EXISTS idx_times_usuario
            ON times (usuario_id, atualizado_em DESC);
    """)
    con.commit()


def email_valido(email):
    if not isinstance(email, str) or len(email) > 254:
        return False
    local, _, dominio = email.partition("@")
    if (not local or local.startswith(".") or local.endswith(".")
            or ".." in email or len(local) > 64):
        return False
    return bool(EMAIL_RE.match(email)) and "." in dominio \
        and not dominio.startswith("-") and len(dominio.rsplit(".", 1)[-1]) >= 2


def normalizar_email(email):
    return email.strip().lower()


def cadastrar(email, senha):
    """Retorna id do usuário ou None se o e-mail já existir."""
    con = conectar()
    try:
        cur = con.execute(
            "INSERT INTO usuarios (email, senha_hash, criado_em) VALUES (?, ?, ?)",
            (email, _hasher.hash(senha), time.time()))
        con.commit()
        return cur.lastrowid
    except sqlite3.IntegrityError:
        return None
    finally:
        con.close()


def autenticar(email, senha):
    """Retorna id ou None. Mesma resposta/tempo exista ou não o e-mail."""
    con = conectar()
    try:
        linha = con.execute("SELECT id, senha_hash FROM usuarios WHERE email = ?",
                            (email,)).fetchone()
    finally:
        con.close()
    try:
        _hasher.verify(linha["senha_hash"] if linha else _HASH_FALSO, senha)
    except VerificationError:  # senha errada ou hash ilegível: mesmo 401
        return None
    if not linha:
        return None
    if _hasher.check_needs_rehash(linha["senha_hash"]):
        con = conectar()
        try:
            con.execute("UPDATE usuarios SET senha_hash = ? WHERE id = ?",
                        (_hasher.hash(senha), linha["id"]))
            con.commit()
        finally:
            con.close()
    return linha["id"]


def criar_sessao(usuario_id):
    token = secrets.token_urlsafe(32)
    agora = time.time()
    con = conectar()
    try:
        con.execute("BEGIN IMMEDIATE")
        con.execute("DELETE FROM sessoes WHERE expira_em < ?", (agora,))
        con.execute("INSERT INTO sessoes VALUES (?, ?, ?, ?)",
                    (_hash_token(token), usuario_id, agora, agora + SESSAO_SEGUNDOS))
        # Teto por usuário: login em loop não enche o banco de sessões;
        # as mais antigas caem (a nova sempre fica).
        con.execute(
            """DELETE FROM sessoes WHERE usuario_id = ? AND token_hash NOT IN
               (SELECT token_hash FROM sessoes WHERE usuario_id = ?
                ORDER BY criado_em DESC, rowid DESC LIMIT ?)""",
            (usuario_id, usuario_id, MAX_SESSOES_POR_USUARIO))
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()
    return token


def usuario_da_sessao(token):
    if not token:
        return None
    con = conectar()
    try:
        linha = con.execute(
            """SELECT u.id, u.email FROM sessoes s
               JOIN usuarios u ON u.id = s.usuario_id
               WHERE s.token_hash = ? AND s.expira_em > ?""",
            (_hash_token(token), time.time())).fetchone()
        return dict(linha) if linha else None
    finally:
        con.close()


def encerrar_sessao(token):
    if not token:
        return
    con = conectar()
    try:
        con.execute("DELETE FROM sessoes WHERE token_hash = ?", (_hash_token(token),))
        con.commit()
    finally:
        con.close()


def trocar_senha(usuario_id, nova_senha):
    """Troca a senha e revoga TODAS as sessões (quem chamou emite uma nova)."""
    con = conectar()
    try:
        con.execute("UPDATE usuarios SET senha_hash = ? WHERE id = ?",
                    (_hasher.hash(nova_senha), usuario_id))
        con.execute("DELETE FROM sessoes WHERE usuario_id = ?", (usuario_id,))
        con.commit()
    finally:
        con.close()


def encerrar_todas_sessoes(usuario_id):
    """'Sair de todos os aparelhos'."""
    con = conectar()
    try:
        con.execute("DELETE FROM sessoes WHERE usuario_id = ?", (usuario_id,))
        con.commit()
    finally:
        con.close()


def excluir_conta(usuario_id):
    con = conectar()
    try:
        con.execute("DELETE FROM usuarios WHERE id = ?", (usuario_id,))
        con.commit()  # sessoes e times caem por ON DELETE CASCADE
    finally:
        con.close()


def _time_dict(linha):
    try:
        nomes = json.loads(linha["nomes"])
        if not isinstance(nomes, list):
            nomes = []
    except ValueError:
        nomes = []  # linha corrompida não derruba a listagem inteira
    return {"id": linha["id"], "nome": linha["nome"], "nomes": nomes,
            "criado_em": linha["criado_em"], "atualizado_em": linha["atualizado_em"]}


def salvar_time(usuario_id, nome, nomes):
    """Retorna o time salvo ou None se bateu o limite por usuário."""
    con = conectar()
    try:
        # BEGIN IMMEDIATE: contar+inserir atômico, senão dois salvamentos
        # simultâneos furam o limite.
        con.execute("BEGIN IMMEDIATE")
        total = con.execute("SELECT COUNT(*) c FROM times WHERE usuario_id = ?",
                            (usuario_id,)).fetchone()["c"]
        if total >= MAX_TIMES_POR_USUARIO:
            con.rollback()
            return None
        agora = time.time()
        cur = con.execute(
            "INSERT INTO times (usuario_id, nome, nomes, criado_em, atualizado_em) "
            "VALUES (?, ?, ?, ?, ?)",
            (usuario_id, nome, json.dumps(nomes), agora, agora))
        linha = con.execute("SELECT * FROM times WHERE id = ?",
                            (cur.lastrowid,)).fetchone()
        con.commit()
        return _time_dict(linha)
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


def listar_times(usuario_id):
    con = conectar()
    try:
        linhas = con.execute(
            "SELECT * FROM times WHERE usuario_id = ? ORDER BY atualizado_em DESC",
            (usuario_id,)).fetchall()
        return [_time_dict(l) for l in linhas]
    finally:
        con.close()


def obter_time(usuario_id, time_id):
    con = conectar()
    try:
        linha = con.execute(
            "SELECT * FROM times WHERE id = ? AND usuario_id = ?",
            (time_id, usuario_id)).fetchone()
        return _time_dict(linha) if linha else None
    finally:
        con.close()


def excluir_time(usuario_id, time_id):
    con = conectar()
    try:
        cur = con.execute("DELETE FROM times WHERE id = ? AND usuario_id = ?",
                          (time_id, usuario_id))
        con.commit()
        return cur.rowcount > 0
    finally:
        con.close()
