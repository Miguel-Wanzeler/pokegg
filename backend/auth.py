"""Login + times salvos do PokeGG (SQLite local, fora do git).

Senha: Argon2id (argon2-cffi). Sessão: token opaco aleatório no cookie
(httpOnly + SameSite=Lax); no banco guarda só o HMAC-SHA256 do token, com
o segredo vindo de POKEGG_SESSION_SECRET. Sem o segredo, usa fallback de
desenvolvimento rotulado — em produção (POKEGG_ENV=production) o app
recusa subir sem segredo. Decisão sessão opaca vs JWT: ver
docs/DECISAO-AUTENTICACAO.md (resumo: web same-site com estado no
servidor ganha revogação instantânea; JWT não traria ganho aqui).
2FA TOTP opcional, sessões/dispositivos listáveis e revogáveis, tokens
de confirmação/recuperação de e-mail (envio em email_envio.py).
"""
import base64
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

# Argon2id perfil RFC 9106 "memória baixa": m=64 MiB, t=3, p=4 — bem
# acima do mínimo OWASP (m=19 MiB, t=2, p=1). Explícito para uma troca
# de padrão da lib nunca enfraquecer em silêncio; check_needs_rehash no
# login migra hashes antigos quando isto mudar.
_hasher = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=4,
                         hash_len=32, salt_len=16)
# Hash descartável para igualar o tempo de login de e-mail inexistente.
_HASH_FALSO = _hasher.hash(secrets.token_urlsafe(24))

# Cada Argon2 aloca 64 MiB: sem teto, dezenas de logins simultâneos de
# IPs distintos derrubam a instância por memória. No máx. 4 hashes ao
# mesmo tempo (fila curta); estourando a espera, 429 honesto.
_semaforo_hash = threading.BoundedSemaphore(4)


class SobrecargaAuth(Exception):
    """Hashes demais ao mesmo tempo; quem chama responde 429."""


def _hash_senha(senha):
    if not _semaforo_hash.acquire(timeout=10):
        raise SobrecargaAuth()
    try:
        return _hasher.hash(senha)
    finally:
        _semaforo_hash.release()


def _verificar_senha(hash_guardado, senha):
    if not _semaforo_hash.acquire(timeout=10):
        raise SobrecargaAuth()
    try:
        _hasher.verify(hash_guardado, senha)
    finally:
        _semaforo_hash.release()


_SENHAS_COMUNS = {
    "12345678", "123456789", "1234567890", "senha123", "senha1234",
    "password", "password1", "qwerty123", "abc12345", "11111111",
    "00000000", "87654321", "futebol1", "pokemon1", "pokemom123",
    "brasil123", "amor1234", "deus1234", "admin123", "letmein1",
    "iloveyou", "monkey123", "dragon123", "master123", "sunshine",
    "princess", "football", "baseball", "superman", "batman123",
    "mudar123", "trocar123", "usuario1", "teste123", "abcd1234",
}


def senha_fraca(senha, email=""):
    """Motivo se a senha é fraca demais, senão None. Lista curta das
    mais vazadas + óbvias derivadas do próprio e-mail; comprimento
    (8–128) já é validado na borda."""
    baixa = senha.lower()
    if baixa in _SENHAS_COMUNS:
        return "Essa senha é comum demais. Escolhe outra."
    local = email.split("@")[0].lower() if email else ""
    if local and len(local) >= 4 and baixa == local:
        return "A senha não pode ser igual ao seu e-mail."
    if len(set(senha)) == 1:
        return "Essa senha é fraca demais. Escolhe outra."
    return None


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
        # Banco guarda hash de senha/sessão: só o dono lê (best effort;
        # volume pode ignorar chmod).
        for sufixo in ("", "-wal", "-shm"):
            try:
                os.chmod(str(caminho) + sufixo, 0o600)
            except OSError:
                pass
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
        CREATE TABLE IF NOT EXISTS tokens_email (
            token_hash TEXT PRIMARY KEY,
            usuario_id INTEGER NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
            tipo TEXT NOT NULL,
            criado_em REAL NOT NULL,
            expira_em REAL NOT NULL,
            usado_em REAL
        );
        CREATE TABLE IF NOT EXISTS desafios_2fa (
            token_hash TEXT PRIMARY KEY,
            usuario_id INTEGER NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
            criado_em REAL NOT NULL,
            expira_em REAL NOT NULL,
            tentativas INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS codigos_recuperacao (
            id INTEGER PRIMARY KEY,
            usuario_id INTEGER NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
            codigo_hash TEXT NOT NULL UNIQUE,
            usado_em REAL
        );
        CREATE INDEX IF NOT EXISTS idx_tokens_email_usuario
            ON tokens_email (usuario_id, tipo, criado_em DESC);
    """)
    # Migrações aditivas (banco de produção já existe): coluna nova com
    # default seguro; contas antigas nascem "e-mail confirmado" porque
    # foram criadas antes de existir confirmação (não trancar ninguém).
    colunas = {
        "usuarios": {
            "email_confirmado": "INTEGER NOT NULL DEFAULT 1",
            "totp_secret": "TEXT",
            "totp_pendente": "TEXT",
            "totp_ultimo_contador": "INTEGER NOT NULL DEFAULT -1",
        },
        "sessoes": {
            "ultimo_uso_em": "REAL NOT NULL DEFAULT 0",
            "user_agent": "TEXT NOT NULL DEFAULT ''",
        },
    }
    for tabela, novas in colunas.items():
        existentes = {l["name"] for l in
                      con.execute(f"PRAGMA table_info({tabela})")}
        for nome, tipo in novas.items():
            if nome not in existentes:
                con.execute(f"ALTER TABLE {tabela} ADD COLUMN {nome} {tipo}")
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


def cadastrar(email, senha, email_confirmado=True):
    """Retorna id do usuário ou None se o e-mail já existir."""
    con = conectar()
    try:
        cur = con.execute(
            "INSERT INTO usuarios (email, senha_hash, criado_em, email_confirmado) "
            "VALUES (?, ?, ?, ?)",
            (email, _hash_senha(senha), time.time(), 1 if email_confirmado else 0))
        con.commit()
        return cur.lastrowid
    except sqlite3.IntegrityError:
        return None
    finally:
        con.close()


def autenticar(email, senha):
    """Retorna id ou None. Mesma resposta/tempo exista ou não o e-mail."""
    dados = autenticar_completo(email, senha)
    return dados["id"] if dados else None


def autenticar_completo(email, senha):
    """Como autenticar, mas devolve também flags p/ o fluxo de login
    (e-mail confirmado, 2FA ativo) — só DEPOIS da senha conferir."""
    con = conectar()
    try:
        linha = con.execute(
            "SELECT id, email, senha_hash, email_confirmado, totp_secret "
            "FROM usuarios WHERE email = ?", (email,)).fetchone()
    finally:
        con.close()
    try:
        _verificar_senha(linha["senha_hash"] if linha else _HASH_FALSO, senha)
    except VerificationError:  # senha errada ou hash ilegível: mesmo 401
        return None
    if not linha:
        return None
    if _hasher.check_needs_rehash(linha["senha_hash"]):
        con = conectar()
        try:
            con.execute("UPDATE usuarios SET senha_hash = ? WHERE id = ?",
                        (_hash_senha(senha), linha["id"]))
            con.commit()
        finally:
            con.close()
    return {"id": linha["id"], "email": linha["email"],
            "email_confirmado": bool(linha["email_confirmado"]),
            "totp_ativo": bool(linha["totp_secret"])}


def usuario_id_por_email(email):
    con = conectar()
    try:
        linha = con.execute("SELECT id FROM usuarios WHERE email = ?",
                            (email,)).fetchone()
        return linha["id"] if linha else None
    finally:
        con.close()


def dados_da_conta(usuario_id):
    """Dados da própria conta p/ exportação LGPD (sem segredos)."""
    con = conectar()
    try:
        linha = con.execute(
            "SELECT email, criado_em, email_confirmado, totp_secret "
            "FROM usuarios WHERE id = ?", (usuario_id,)).fetchone()
        if not linha:
            return None
        return {"email": linha["email"], "criado_em": linha["criado_em"],
                "email_confirmado": bool(linha["email_confirmado"]),
                "dois_fatores_ativo": bool(linha["totp_secret"])}
    finally:
        con.close()


def criar_sessao(usuario_id, user_agent=""):
    token = secrets.token_urlsafe(32)  # 256 bits de entropia
    agora = time.time()
    con = conectar()
    try:
        con.execute("BEGIN IMMEDIATE")
        con.execute("DELETE FROM sessoes WHERE expira_em < ?", (agora,))
        con.execute(
            "INSERT INTO sessoes (token_hash, usuario_id, criado_em, expira_em, "
            "ultimo_uso_em, user_agent) VALUES (?, ?, ?, ?, ?, ?)",
            (_hash_token(token), usuario_id, agora, agora + SESSAO_SEGUNDOS,
             agora, str(user_agent or "")[:200]))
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
        agora = time.time()
        linha = con.execute(
            """SELECT u.id, u.email, u.email_confirmado, u.totp_secret,
                      s.ultimo_uso_em, s.criado_em
               FROM sessoes s JOIN usuarios u ON u.id = s.usuario_id
               WHERE s.token_hash = ? AND s.expira_em > ?""",
            (_hash_token(token), agora)).fetchone()
        if not linha:
            return None
        # Último uso p/ a lista de dispositivos, gravado no máx. 1x/h
        # (não transformar cada leitura em escrita no SQLite).
        if agora - max(linha["ultimo_uso_em"], linha["criado_em"]) > 3600:
            con.execute("UPDATE sessoes SET ultimo_uso_em = ? "
                        "WHERE token_hash = ?", (agora, _hash_token(token)))
            con.commit()
        return {"id": linha["id"], "email": linha["email"],
                "email_confirmado": bool(linha["email_confirmado"]),
                "totp_ativo": bool(linha["totp_secret"])}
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
                    (_hash_senha(nova_senha), usuario_id))
        con.execute("DELETE FROM sessoes WHERE usuario_id = ?", (usuario_id,))
        # Link de recuperação/desafio 2FA pendente morre junto.
        con.execute("DELETE FROM tokens_email WHERE usuario_id = ? AND tipo = 'recuperacao'",
                    (usuario_id,))
        con.execute("DELETE FROM desafios_2fa WHERE usuario_id = ?", (usuario_id,))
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


# ---------- sessões / dispositivos ativos ----------

def listar_sessoes(usuario_id, token_atual=None):
    """Sessões vivas da conta. O id exposto é um prefixo do HMAC (não
    serve como credencial); serve só para revogar aquela sessão."""
    hash_atual = _hash_token(token_atual) if token_atual else ""
    con = conectar()
    try:
        linhas = con.execute(
            "SELECT token_hash, criado_em, expira_em, ultimo_uso_em, user_agent "
            "FROM sessoes WHERE usuario_id = ? AND expira_em > ? "
            "ORDER BY criado_em DESC", (usuario_id, time.time())).fetchall()
        return [{"id": l["token_hash"][:16], "criado_em": l["criado_em"],
                 "ultimo_uso_em": max(l["ultimo_uso_em"], l["criado_em"]),
                 "expira_em": l["expira_em"], "user_agent": l["user_agent"],
                 "atual": l["token_hash"] == hash_atual} for l in linhas]
    finally:
        con.close()


def revogar_sessao(usuario_id, sessao_id, token_atual=None):
    """Revoga uma sessão da própria conta pelo id da listagem.
    Retorna (revogou, era_a_atual)."""
    if not re.fullmatch(r"[0-9a-f]{16}", sessao_id or ""):
        return False, False
    hash_atual = _hash_token(token_atual) if token_atual else ""
    con = conectar()
    try:
        linha = con.execute(
            "SELECT token_hash FROM sessoes WHERE usuario_id = ? "
            "AND substr(token_hash, 1, 16) = ?",
            (usuario_id, sessao_id)).fetchone()
        if not linha:
            return False, False
        con.execute("DELETE FROM sessoes WHERE token_hash = ?",
                    (linha["token_hash"],))
        con.commit()
        return True, linha["token_hash"] == hash_atual
    finally:
        con.close()


# ---------- 2FA TOTP (RFC 6238, só stdlib) ----------

def codigo_totp(segredo_b32, instante=None):
    """Código de 6 dígitos do instante (janela de 30s, HMAC-SHA1)."""
    contador = int((time.time() if instante is None else instante) // 30)
    return _totp_do_contador(segredo_b32, contador), contador


def _totp_do_contador(segredo_b32, contador):
    chave = base64.b32decode(segredo_b32)
    digest = hmac.new(chave, contador.to_bytes(8, "big"), hashlib.sha1).digest()
    corte = digest[-1] & 0x0F
    numero = int.from_bytes(digest[corte:corte + 4], "big") & 0x7FFFFFFF
    return f"{numero % 1_000_000:06d}"


def _contador_totp_valido(segredo_b32, codigo, ultimo_contador):
    """Contador aceito (±1 janela p/ relógio torto) ou None. Contador
    já usado não vale de novo: código capturado não tem replay."""
    codigo = re.sub(r"\D", "", str(codigo or ""))
    if len(codigo) != 6:
        return None
    agora = int(time.time() // 30)
    for contador in (agora - 1, agora, agora + 1):
        if contador <= ultimo_contador:
            continue
        if hmac.compare_digest(_totp_do_contador(segredo_b32, contador), codigo):
            return contador
    return None


def iniciar_2fa(usuario_id):
    """Gera segredo pendente (só ativa ao confirmar com um código).
    Retorna o segredo base32 ou None se já houver 2FA ativo."""
    segredo = base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")
    segredo += "=" * (-len(segredo) % 8)
    con = conectar()
    try:
        cur = con.execute(
            "UPDATE usuarios SET totp_pendente = ? WHERE id = ? "
            "AND totp_secret IS NULL", (segredo, usuario_id))
        con.commit()
        return segredo if cur.rowcount else None
    finally:
        con.close()


_ALFABETO_CODIGO = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # sem 0/O/1/I/L


def _hash_codigo_recuperacao(codigo):
    normalizado = re.sub(r"[^A-Z0-9]", "", str(codigo or "").upper())
    return hashlib.sha256(normalizado.encode()).hexdigest()


def confirmar_2fa(usuario_id, codigo):
    """Ativa o 2FA pendente; retorna os códigos de recuperação (só
    aparecem esta vez; no banco vai o SHA-256 de cada um) ou None."""
    con = conectar()
    try:
        linha = con.execute(
            "SELECT totp_pendente, totp_ultimo_contador FROM usuarios "
            "WHERE id = ?", (usuario_id,)).fetchone()
        if not linha or not linha["totp_pendente"]:
            return None
        contador = _contador_totp_valido(
            linha["totp_pendente"], codigo, linha["totp_ultimo_contador"])
        if contador is None:
            return None
        codigos = ["-".join("".join(secrets.choice(_ALFABETO_CODIGO)
                                     for _ in range(5)) for _ in range(2))
                   for _ in range(8)]
        con.execute("BEGIN IMMEDIATE")
        con.execute(
            "UPDATE usuarios SET totp_secret = totp_pendente, "
            "totp_pendente = NULL, totp_ultimo_contador = ? WHERE id = ?",
            (contador, usuario_id))
        con.execute("DELETE FROM codigos_recuperacao WHERE usuario_id = ?",
                    (usuario_id,))
        con.executemany(
            "INSERT INTO codigos_recuperacao (usuario_id, codigo_hash) "
            "VALUES (?, ?)",
            [(usuario_id, _hash_codigo_recuperacao(c)) for c in codigos])
        con.commit()
        return codigos
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


def desativar_2fa(usuario_id):
    con = conectar()
    try:
        con.execute(
            "UPDATE usuarios SET totp_secret = NULL, totp_pendente = NULL, "
            "totp_ultimo_contador = -1 WHERE id = ?", (usuario_id,))
        con.execute("DELETE FROM codigos_recuperacao WHERE usuario_id = ?",
                    (usuario_id,))
        con.execute("DELETE FROM desafios_2fa WHERE usuario_id = ?", (usuario_id,))
        con.commit()
    finally:
        con.close()


DESAFIO_2FA_SEGUNDOS = 600
DESAFIO_2FA_MAX_TENTATIVAS = 5


def criar_desafio_2fa(usuario_id):
    """Token curto pós-senha aguardando o código. No banco, só o HMAC."""
    token = secrets.token_urlsafe(32)
    agora = time.time()
    con = conectar()
    try:
        con.execute("DELETE FROM desafios_2fa WHERE expira_em < ?", (agora,))
        con.execute(
            "INSERT INTO desafios_2fa (token_hash, usuario_id, criado_em, "
            "expira_em) VALUES (?, ?, ?, ?)",
            (_hash_token(token), usuario_id, agora, agora + DESAFIO_2FA_SEGUNDOS))
        con.commit()
        return token
    finally:
        con.close()


def dados_do_desafio_2fa(token):
    if not token:
        return None
    con = conectar()
    try:
        linha = con.execute(
            "SELECT u.id, u.email FROM desafios_2fa d "
            "JOIN usuarios u ON u.id = d.usuario_id "
            "WHERE d.token_hash = ? AND d.expira_em > ?",
            (_hash_token(token), time.time())).fetchone()
        return dict(linha) if linha else None
    finally:
        con.close()


def consumir_desafio_2fa(token, codigo):
    """Valida TOTP ou código de recuperação; retorna usuario_id ou None.
    Desafio morre no sucesso, na expiração ou após 5 erros."""
    if not token:
        return None
    con = conectar()
    try:
        con.execute("BEGIN IMMEDIATE")
        linha = con.execute(
            "SELECT d.usuario_id, d.expira_em, d.tentativas, "
            "u.totp_secret, u.totp_ultimo_contador FROM desafios_2fa d "
            "JOIN usuarios u ON u.id = d.usuario_id WHERE d.token_hash = ?",
            (_hash_token(token),)).fetchone()
        if not linha or linha["expira_em"] <= time.time() \
                or not linha["totp_secret"]:
            if linha:
                con.execute("DELETE FROM desafios_2fa WHERE token_hash = ?",
                            (_hash_token(token),))
                con.commit()
            else:
                con.rollback()
            return None
        contador = _contador_totp_valido(
            linha["totp_secret"], codigo, linha["totp_ultimo_contador"])
        recuperacao = None
        if contador is None:
            recuperacao = con.execute(
                "SELECT id FROM codigos_recuperacao WHERE usuario_id = ? "
                "AND codigo_hash = ? AND usado_em IS NULL",
                (linha["usuario_id"],
                 _hash_codigo_recuperacao(codigo))).fetchone()
        if contador is None and not recuperacao:
            tentativas = linha["tentativas"] + 1
            if tentativas >= DESAFIO_2FA_MAX_TENTATIVAS:
                con.execute("DELETE FROM desafios_2fa WHERE token_hash = ?",
                            (_hash_token(token),))
            else:
                con.execute("UPDATE desafios_2fa SET tentativas = ? "
                            "WHERE token_hash = ?", (tentativas, _hash_token(token)))
            con.commit()
            return None
        if contador is not None:
            con.execute("UPDATE usuarios SET totp_ultimo_contador = ? "
                        "WHERE id = ?", (contador, linha["usuario_id"]))
        if recuperacao:
            con.execute("UPDATE codigos_recuperacao SET usado_em = ? "
                        "WHERE id = ?", (time.time(), recuperacao["id"]))
        con.execute("DELETE FROM desafios_2fa WHERE token_hash = ?",
                    (_hash_token(token),))
        con.commit()
        return linha["usuario_id"]
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


# ---------- tokens de e-mail (confirmação / recuperação) ----------

def criar_token_email(usuario_id, tipo, ttl_segundos, cooldown_segundos=0):
    """Token de uso único; no banco só o HMAC. Invalida os anteriores
    do mesmo tipo. Com cooldown, pedido repetido rápido retorna None
    (quem chama responde genérico igual, sem mandar outro e-mail)."""
    token = secrets.token_urlsafe(32)
    agora = time.time()
    con = conectar()
    try:
        con.execute("BEGIN IMMEDIATE")
        if cooldown_segundos:
            ultimo = con.execute(
                "SELECT MAX(criado_em) m FROM tokens_email "
                "WHERE usuario_id = ? AND tipo = ?",
                (usuario_id, tipo)).fetchone()["m"]
            if ultimo and agora - ultimo < cooldown_segundos:
                con.rollback()
                return None
        con.execute(
            "UPDATE tokens_email SET usado_em = ? WHERE usuario_id = ? "
            "AND tipo = ? AND usado_em IS NULL", (agora, usuario_id, tipo))
        con.execute(
            "INSERT INTO tokens_email (token_hash, usuario_id, tipo, "
            "criado_em, expira_em) VALUES (?, ?, ?, ?, ?)",
            (_hash_token(token), usuario_id, tipo, agora, agora + ttl_segundos))
        con.commit()
        return token
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


def consumir_token_email(token, tipo):
    """Uso único e com expiração; retorna usuario_id ou None."""
    if not token:
        return None
    con = conectar()
    try:
        con.execute("BEGIN IMMEDIATE")
        linha = con.execute(
            "SELECT usuario_id FROM tokens_email WHERE token_hash = ? "
            "AND tipo = ? AND usado_em IS NULL AND expira_em > ?",
            (_hash_token(token), tipo, time.time())).fetchone()
        if not linha:
            con.rollback()
            return None
        con.execute("UPDATE tokens_email SET usado_em = ? WHERE token_hash = ?",
                    (time.time(), _hash_token(token)))
        con.commit()
        return linha["usuario_id"]
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


def marcar_email_confirmado(usuario_id):
    con = conectar()
    try:
        con.execute("UPDATE usuarios SET email_confirmado = 1 WHERE id = ?",
                    (usuario_id,))
        con.commit()
    finally:
        con.close()


def verificar_codigo_2fa(usuario_id, codigo):
    """Confere código TOTP/recuperação fora do login (ex.: desativar
    o 2FA). Mesmo anti-replay e consumo de código de recuperação."""
    con = conectar()
    try:
        con.execute("BEGIN IMMEDIATE")
        linha = con.execute(
            "SELECT totp_secret, totp_ultimo_contador FROM usuarios "
            "WHERE id = ?", (usuario_id,)).fetchone()
        if not linha or not linha["totp_secret"]:
            con.rollback()
            return False
        contador = _contador_totp_valido(
            linha["totp_secret"], codigo, linha["totp_ultimo_contador"])
        recuperacao = None
        if contador is None:
            recuperacao = con.execute(
                "SELECT id FROM codigos_recuperacao WHERE usuario_id = ? "
                "AND codigo_hash = ? AND usado_em IS NULL",
                (usuario_id, _hash_codigo_recuperacao(codigo))).fetchone()
        if contador is None and not recuperacao:
            con.rollback()
            return False
        if contador is not None:
            con.execute("UPDATE usuarios SET totp_ultimo_contador = ? "
                        "WHERE id = ?", (contador, usuario_id))
        if recuperacao:
            con.execute("UPDATE codigos_recuperacao SET usado_em = ? "
                        "WHERE id = ?", (time.time(), recuperacao["id"]))
        con.commit()
        return True
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()
