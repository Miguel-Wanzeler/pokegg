"""Login + times salvos do PokeGG (SQLite local, fora do git).

Senha: Argon2id (argon2-cffi). Sessão: token opaco aleatório no cookie
(httpOnly + SameSite=Lax, 7 dias no máximo e 48h sem uso); no banco
guarda só o HMAC-SHA256 do token, com o segredo vindo de
POKEGG_SESSION_SECRET. Sem o segredo, o app RECUSA subir — o fallback
de desenvolvimento só existe com POKEGG_ENV=development explícito, para
um deploy fora do Railway sem env nunca rodar com segredo público.
Segredo TOTP guardado criptografado (Fernet, chave derivada do segredo
de sessão ou de POKEGG_TOTP_KEY). Decisão sessão opaca vs JWT: ver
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
from cryptography.fernet import Fernet, InvalidToken

BASE = Path(__file__).parent
log = logging.getLogger("pokegg.auth")

COOKIE = "pokegg_sessao"
SESSAO_SEGUNDOS = 7 * 24 * 3600
SESSAO_IDLE_SEGUNDOS = 48 * 3600  # sem uso por 48h, a sessão morre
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
    # bases p/ pegar a mesma senha com qualquer sufixo numérico
    "senha", "password", "qwerty", "futebol", "pokemon", "brasil",
    "amor", "admin", "letmein", "monkey", "dragon", "master", "mudar",
    "trocar", "usuario", "teste", "welcome", "login", "secret",
}


SENHA_MINIMA = 10  # senhas NOVAS; login aceita as antigas de 8


def senha_fraca(senha, email=""):
    """Motivo se a senha é fraca demais, senão None. Mínimo de 10,
    lista curta das mais vazadas (com/sem sufixo numérico), sequências
    óbvias e qualquer derivação do próprio e-mail — inclusive no
    reset, onde quem chama passa o e-mail dono do token."""
    if len(senha) < SENHA_MINIMA:
        return f"A senha precisa de pelo menos {SENHA_MINIMA} caracteres."
    baixa = senha.lower()
    sem_sufixo = re.sub(r"[\d\W_]+$", "", baixa)
    if baixa in _SENHAS_COMUNS or sem_sufixo in _SENHAS_COMUNS:
        return "Essa senha é comum demais. Escolhe outra."
    email_baixo = (email or "").lower()
    local = email_baixo.split("@")[0] if email_baixo else ""
    if email_baixo and (baixa == email_baixo
                        or (len(local) >= 4 and local in baixa)):
        return "A senha não pode ser igual ao seu e-mail nem conter o nome dele."
    if "pokegg" in baixa or "pokemon" in baixa.replace("é", "e"):
        return "Essa senha é óbvia demais para o PokeGG. Escolhe outra."
    if len(set(senha)) <= 2:
        return "Essa senha é fraca demais. Escolhe outra."
    for sequencia in ("0123456789", "9876543210", "abcdefghijklmnopqrstuvwxyz",
                      "qwertyuiop", "asdfghjkl", "zxcvbnm"):
        if baixa in sequencia or sequencia in baixa:
            return "Essa senha é uma sequência óbvia. Escolhe outra."
    return None


def caminho_db():
    return Path(os.environ.get("POKEGG_DB_PATH", BASE / "data" / "pokegg.sqlite3"))


_avisou_sem_segredo = False


# Sinais de hospedagem/produção além do Railway: um deploy em outro
# PaaS/VPS gerenciado sem POKEGG_ENV não pode cair no fallback dev.
_SINAIS_PRODUCAO = (
    "RAILWAY_ENVIRONMENT", "RAILWAY_PUBLIC_DOMAIN", "RAILWAY_PROJECT_ID",
    "RENDER", "RENDER_EXTERNAL_URL", "FLY_APP_NAME", "DYNO",
    "VERCEL", "VERCEL_ENV", "KOYEB_APP_NAME", "AZURE_APP_SERVICE",
    "WEBSITE_INSTANCE_ID", "K_SERVICE",  # Cloud Run
    "GOOGLE_CLOUD_PROJECT", "ECS_CONTAINER_METADATA_URI",
)


def eh_producao():
    """Produção = POKEGG_ENV=production ou hospedagem detectada
    (Railway e outros PaaS; ver seguranca.py, que espelha isto)."""
    if os.environ.get("POKEGG_ENV") == "production":
        return True
    return any(os.environ.get(sinal) for sinal in _SINAIS_PRODUCAO)


def _ambiente_dev():
    """Dev de verdade é EXPLÍCITO: só com POKEGG_ENV=development (ou
    dev/test/local) o fallback de segredo existe. Sem env nenhuma —
    o caso clássico de deploy esquecido fora do Railway — não é dev."""
    if any(os.environ.get(sinal) for sinal in _SINAIS_PRODUCAO):
        return False  # hospedagem detectada vence o "development"
    return os.environ.get("POKEGG_ENV", "").strip().lower() in (
        "development", "dev", "test", "local")


def _segredo():
    global _avisou_sem_segredo
    segredo = os.environ.get("POKEGG_SESSION_SECRET")
    if segredo:
        if len(segredo) < 32:
            raise RuntimeError(
                "POKEGG_SESSION_SECRET curto demais (mín. 32 caracteres)")
        return segredo.encode()
    if not _ambiente_dev():
        raise RuntimeError(
            "POKEGG_SESSION_SECRET é obrigatório: defina um segredo forte "
            "(mín. 32) no ambiente do servidor. Para rodar local sem ele, "
            "defina POKEGG_ENV=development explicitamente.")
    if not _avisou_sem_segredo:
        _avisou_sem_segredo = True
        log.warning("POKEGG_ENV=development sem POKEGG_SESSION_SECRET: "
                    "usando segredo de DESENVOLVIMENTO (só local).")
    return b"dev-inseguro-so-com-pokegg-env-development"


# Fora de dev explícito, sem segredo o app nem sobe — nunca roda com
# segredo público, no Railway ou em qualquer outra hospedagem.
if not _ambiente_dev():
    _segredo()


def _hash_token(token):
    return hmac.new(_segredo(), token.encode(), hashlib.sha256).hexdigest()

# ---------- segredo TOTP criptografado em repouso ----------
# No banco (e portanto no backup) o segredo TOTP vai como
# "enc:v1:<Fernet>", nunca em texto puro: vazar o SQLite/backup não
# entrega o segundo fator de todo mundo. A chave vem de
# POKEGG_TOTP_KEY (Fernet, 44 chars) ou é derivada do segredo de
# sessão com separação de domínio. Trocar o segredo de sessão sem
# POKEGG_TOTP_KEY própria torna os TOTP ilegíveis (usuário reativa
# com código de recuperação/reset) — por isso a env própria é a
# recomendada em produção. Linhas antigas em texto puro são lidas e
# recriptografadas na primeira oportunidade (migração preguiçosa).

_PREFIXO_TOTP_ENC = "enc:v1:"


def _fernet_totp():
    chave = os.environ.get("POKEGG_TOTP_KEY", "").strip()
    if chave:
        try:
            return Fernet(chave.encode())
        except (ValueError, TypeError):
            raise RuntimeError(
                "POKEGG_TOTP_KEY inválida: gere com "
                "python -c \"from cryptography.fernet import Fernet; "
                "print(Fernet.generate_key().decode())\"")
    derivada = hmac.new(_segredo(), b"pokegg-totp-v1", hashlib.sha256).digest()
    return Fernet(base64.urlsafe_b64encode(derivada))


def _criptografar_totp(segredo_b32):
    if not segredo_b32:
        return segredo_b32
    return _PREFIXO_TOTP_ENC + _fernet_totp().encrypt(
        segredo_b32.encode()).decode()


def _descriptografar_totp(guardado):
    """Segredo em claro ou None se ilegível (chave trocada/corrompido).
    Sem prefixo = linha antiga em texto puro (migração preguiçosa)."""
    if not guardado:
        return None
    if not guardado.startswith(_PREFIXO_TOTP_ENC):
        return guardado
    try:
        return _fernet_totp().decrypt(
            guardado[len(_PREFIXO_TOTP_ENC):].encode()).decode()
    except (InvalidToken, ValueError, UnicodeDecodeError):
        log.warning("segredo TOTP ilegível (chave mudou?); tratando como ausente")
        return None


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
    # Conta excluída não fica legível nas páginas livres do arquivo
    # (nem no backup): o SQLite zera o conteúdo apagado.
    con.execute("PRAGMA secure_delete = ON")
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
        CREATE TABLE IF NOT EXISTS rate_limit (
            balde TEXT NOT NULL,
            chave_hash TEXT NOT NULL,
            instante REAL NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_rate_limit
            ON rate_limit (balde, chave_hash, instante);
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
            # Trava 2FA ACUMULADA por conta (banco, não memória):
            # login com senha certa NÃO zera; só código certo zera.
            "totp_falhas": "INTEGER NOT NULL DEFAULT 0",
            "totp_ultima_falha_em": "REAL NOT NULL DEFAULT 0",
            "totp_bloqueado_ate": "REAL NOT NULL DEFAULT 0",
            # Conta criada SEM provedor de e-mail (revisão 2026-12-21):
            # a senha foi definida sem provar a caixa de entrada, então
            # confirmar o e-mail depois é recuperação de posse — a
            # senha antiga é invalidada (ver confirmar_email).
            "criada_sem_provedor": "INTEGER NOT NULL DEFAULT 0",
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
                if nome == "criada_sem_provedor":
                    # Legadas já no banco, sem a marca: conta NÃO
                    # confirmada é tratada como criada sem provedor
                    # (default seguro — pode ser squatting). Conta já
                    # confirmada não é mexida.
                    con.execute(
                        "UPDATE usuarios SET criada_sem_provedor = 1 "
                        "WHERE email_confirmado = 0")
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


def cadastrar(email, senha, email_confirmado=True, criada_sem_provedor=False):
    """Retorna id do usuário ou None se o e-mail já existir.
    criada_sem_provedor marca conta cuja senha foi definida sem provar
    a caixa de entrada (sem provedor p/ confirmar): ao confirmar o
    e-mail, a posse é recuperada e a senha antiga morre."""
    con = conectar()
    try:
        cur = con.execute(
            "INSERT INTO usuarios (email, senha_hash, criado_em, "
            "email_confirmado, criada_sem_provedor) VALUES (?, ?, ?, ?, ?)",
            (email, _hash_senha(senha), time.time(),
             1 if email_confirmado else 0,
             1 if criada_sem_provedor else 0))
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
        # Idle timeout: 48h sem uso mata a sessão mesmo dentro dos
        # 7 dias absolutos (sessão roubada esquecida não vive 1 semana).
        if agora - max(linha["ultimo_uso_em"], linha["criado_em"]) \
                > SESSAO_IDLE_SEGUNDOS:
            con.execute("DELETE FROM sessoes WHERE token_hash = ?",
                        (_hash_token(token),))
            con.commit()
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


def trocar_senha(usuario_id, nova_senha, limpar_trava_2fa=False):
    """Troca a senha e revoga TODAS as sessões (quem chamou emite uma
    nova). A trava 2FA só zera no reset por e-mail (dono provou a
    caixa de entrada): zerar na troca logada deixaria quem tem sessão
    + senha resetar a trava em loop para chutar o código."""
    con = conectar()
    try:
        con.execute("UPDATE usuarios SET senha_hash = ? WHERE id = ?",
                    (_hash_senha(nova_senha), usuario_id))
        con.execute("DELETE FROM sessoes WHERE usuario_id = ?", (usuario_id,))
        # Link de recuperação/desafio 2FA pendente morre junto.
        con.execute("DELETE FROM tokens_email WHERE usuario_id = ? AND tipo = 'recuperacao'",
                    (usuario_id,))
        con.execute("DELETE FROM desafios_2fa WHERE usuario_id = ?", (usuario_id,))
        if limpar_trava_2fa:
            _limpar_falhas_2fa(con, usuario_id)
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
            "AND MAX(ultimo_uso_em, criado_em) > ? "
            "ORDER BY criado_em DESC",
            (usuario_id, time.time(),
             time.time() - SESSAO_IDLE_SEGUNDOS)).fetchall()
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
            "AND totp_secret IS NULL",
            (_criptografar_totp(segredo), usuario_id))
        con.commit()
        return segredo if cur.rowcount else None
    finally:
        con.close()


_ALFABETO_CODIGO = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # sem 0/O/1/I/L


def _hash_codigo_recuperacao(codigo):
    normalizado = re.sub(r"[^A-Z0-9]", "", str(codigo or "").upper())
    return hashlib.sha256(normalizado.encode()).hexdigest()


# Trava 2FA acumulada POR CONTA, no banco: chute de TOTP distribuído
# (re-login com senha certa entre desafios, troca de IP, restart do
# app) não zera nada. Só código certo (ou troca/reset de senha) zera.
# 10 falhas em 1h -> 15min sem nem conferir código. Quem tem só a
# senha consegue no máximo atrasar o dono 15min; quem chuta código
# fica limitado a ~40 chutes/dia contra 1 milhão de combinações.
TOTP_MAX_FALHAS = 10
TOTP_JANELA_FALHAS = 3600
TOTP_BLOQUEIO_SEGUNDOS = 900


def bloqueio_2fa_restante(usuario_id):
    """Segundos restantes de trava 2FA da conta (0 = livre)."""
    con = conectar()
    try:
        linha = con.execute(
            "SELECT totp_bloqueado_ate FROM usuarios WHERE id = ?",
            (usuario_id,)).fetchone()
        if not linha:
            return 0
        return max(0, int(linha["totp_bloqueado_ate"] - time.time()) + 1) \
            if linha["totp_bloqueado_ate"] > time.time() else 0
    finally:
        con.close()


def _registrar_falha_2fa(con, usuario_id):
    """Conta +1 falha acumulada (quem chama commita)."""
    agora = time.time()
    linha = con.execute(
        "SELECT totp_falhas, totp_ultima_falha_em, totp_bloqueado_ate "
        "FROM usuarios WHERE id = ?", (usuario_id,)).fetchone()
    if not linha:
        return
    falhas = linha["totp_falhas"]
    if agora - linha["totp_ultima_falha_em"] > TOTP_JANELA_FALHAS:
        falhas = 0  # falha velha não pesa para sempre
    falhas += 1
    bloqueado_ate = linha["totp_bloqueado_ate"]
    if falhas >= TOTP_MAX_FALHAS:
        bloqueado_ate = agora + TOTP_BLOQUEIO_SEGUNDOS
    con.execute(
        "UPDATE usuarios SET totp_falhas = ?, totp_ultima_falha_em = ?, "
        "totp_bloqueado_ate = ? WHERE id = ?",
        (falhas, agora, bloqueado_ate, usuario_id))


def _limpar_falhas_2fa(con, usuario_id):
    con.execute(
        "UPDATE usuarios SET totp_falhas = 0, totp_ultima_falha_em = 0, "
        "totp_bloqueado_ate = 0 WHERE id = ?", (usuario_id,))


def _recriptografar_se_legado(con, usuario_id, coluna, guardado):
    """Migração preguiçosa: segredo antigo em texto puro vira enc:v1."""
    if guardado and not guardado.startswith(_PREFIXO_TOTP_ENC):
        con.execute(f"UPDATE usuarios SET {coluna} = ? WHERE id = ?",
                    (_criptografar_totp(guardado), usuario_id))


def confirmar_2fa(usuario_id, codigo):
    """Ativa o 2FA pendente; retorna os códigos de recuperação (só
    aparecem esta vez; no banco vai o SHA-256 de cada um) ou None."""
    if bloqueio_2fa_restante(usuario_id):
        return None
    con = conectar()
    try:
        con.execute("BEGIN IMMEDIATE")
        linha = con.execute(
            "SELECT totp_pendente, totp_ultimo_contador FROM usuarios "
            "WHERE id = ?", (usuario_id,)).fetchone()
        pendente = _descriptografar_totp(
            linha["totp_pendente"]) if linha else None
        if not pendente:
            con.rollback()
            return None
        contador = _contador_totp_valido(
            pendente, codigo, linha["totp_ultimo_contador"])
        if contador is None:
            _registrar_falha_2fa(con, usuario_id)
            con.commit()
            return None
        codigos = ["-".join("".join(secrets.choice(_ALFABETO_CODIGO)
                                     for _ in range(5)) for _ in range(2))
                   for _ in range(8)]
        con.execute(
            "UPDATE usuarios SET totp_secret = ?, "
            "totp_pendente = NULL, totp_ultimo_contador = ? WHERE id = ?",
            (_criptografar_totp(pendente), contador, usuario_id))
        _limpar_falhas_2fa(con, usuario_id)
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
            "totp_ultimo_contador = -1, totp_falhas = 0, "
            "totp_ultima_falha_em = 0, totp_bloqueado_ate = 0 "
            "WHERE id = ?", (usuario_id,))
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
            "u.totp_secret, u.totp_ultimo_contador, u.totp_bloqueado_ate "
            "FROM desafios_2fa d "
            "JOIN usuarios u ON u.id = d.usuario_id WHERE d.token_hash = ?",
            (_hash_token(token),)).fetchone()
        if linha and linha["totp_bloqueado_ate"] > time.time():
            # Trava acumulada: nem confere o código (conferir seria o
            # oráculo do chute). O desafio não é consumido.
            con.rollback()
            return None
        if not linha or linha["expira_em"] <= time.time() \
                or not linha["totp_secret"]:
            if linha:
                con.execute("DELETE FROM desafios_2fa WHERE token_hash = ?",
                            (_hash_token(token),))
                con.commit()
            else:
                con.rollback()
            return None
        segredo = _descriptografar_totp(linha["totp_secret"])
        _recriptografar_se_legado(con, linha["usuario_id"], "totp_secret",
                                  linha["totp_secret"])
        contador = (_contador_totp_valido(
            segredo, codigo, linha["totp_ultimo_contador"])
            if segredo else None)
        recuperacao = None
        if contador is None:
            recuperacao = con.execute(
                "SELECT id FROM codigos_recuperacao WHERE usuario_id = ? "
                "AND codigo_hash = ? AND usado_em IS NULL",
                (linha["usuario_id"],
                 _hash_codigo_recuperacao(codigo))).fetchone()
        if contador is None and not recuperacao:
            _registrar_falha_2fa(con, linha["usuario_id"])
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
        _limpar_falhas_2fa(con, linha["usuario_id"])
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
    """Marca confirmado e limpa a marca pré-provedor. Uso: reset de
    senha pelo link do e-mail (dono provou a caixa E definiu senha
    nova). A confirmação comum passa por confirmar_email."""
    con = conectar()
    try:
        con.execute("UPDATE usuarios SET email_confirmado = 1, "
                    "criada_sem_provedor = 0 WHERE id = ?", (usuario_id,))
        con.commit()
    finally:
        con.close()


def confirmar_email(usuario_id):
    """Confirma o e-mail. Retorna (email, precisa_nova_senha) ou None.

    Conta criada COM provedor: confirmação comum, a senha que a
    pessoa acabou de criar continua valendo.

    Conta criada SEM provedor (ou legada não confirmada na migração):
    quem cadastrou pode não ser o dono do e-mail (squatting/
    pré-sequestro). Confirmar é recuperação de posse: revoga todas
    as sessões, invalida a senha antiga (hash de um segredo aleatório
    que ninguém conhece), desliga 2FA/códigos que o cadastrante possa
    ter ativado e exige senha nova pelo fluxo de recuperação. Sem
    isto, o dono confirmaria e herdaria a conta com a senha — e as
    sessões — de quem cadastrou o e-mail dele."""
    con = conectar()
    try:
        con.execute("BEGIN IMMEDIATE")
        linha = con.execute(
            "SELECT email, email_confirmado, criada_sem_provedor "
            "FROM usuarios WHERE id = ?", (usuario_id,)).fetchone()
        if not linha:
            con.rollback()
            return None
        precisa_nova_senha = bool(linha["criada_sem_provedor"]) \
            and not linha["email_confirmado"]
        if precisa_nova_senha:
            con.execute(
                "UPDATE usuarios SET email_confirmado = 1, "
                "criada_sem_provedor = 0, senha_hash = ?, "
                "totp_secret = NULL, totp_pendente = NULL, "
                "totp_ultimo_contador = -1 WHERE id = ?",
                (_hash_senha(secrets.token_urlsafe(32)), usuario_id))
            _limpar_falhas_2fa(con, usuario_id)
            con.execute("DELETE FROM sessoes WHERE usuario_id = ?",
                        (usuario_id,))
            con.execute("DELETE FROM desafios_2fa WHERE usuario_id = ?",
                        (usuario_id,))
            con.execute("DELETE FROM codigos_recuperacao "
                        "WHERE usuario_id = ?", (usuario_id,))
            # Tokens antigos morrem; o de recuperação p/ a senha nova
            # é criado depois, por quem chama.
            con.execute("DELETE FROM tokens_email WHERE usuario_id = ?",
                        (usuario_id,))
        else:
            con.execute(
                "UPDATE usuarios SET email_confirmado = 1, "
                "criada_sem_provedor = 0 WHERE id = ?", (usuario_id,))
        con.commit()
        return linha["email"], precisa_nova_senha
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


def verificar_codigo_2fa(usuario_id, codigo):
    """Confere código TOTP/recuperação fora do login (ex.: desativar
    o 2FA). Mesmo anti-replay e consumo de código de recuperação."""
    con = conectar()
    try:
        con.execute("BEGIN IMMEDIATE")
        linha = con.execute(
            "SELECT totp_secret, totp_ultimo_contador, totp_bloqueado_ate "
            "FROM usuarios WHERE id = ?", (usuario_id,)).fetchone()
        if not linha or not linha["totp_secret"] \
                or linha["totp_bloqueado_ate"] > time.time():
            con.rollback()
            return False
        segredo = _descriptografar_totp(linha["totp_secret"])
        _recriptografar_se_legado(con, usuario_id, "totp_secret",
                                  linha["totp_secret"])
        contador = (_contador_totp_valido(
            segredo, codigo, linha["totp_ultimo_contador"])
            if segredo else None)
        recuperacao = None
        if contador is None:
            recuperacao = con.execute(
                "SELECT id FROM codigos_recuperacao WHERE usuario_id = ? "
                "AND codigo_hash = ? AND usado_em IS NULL",
                (usuario_id, _hash_codigo_recuperacao(codigo))).fetchone()
        if contador is None and not recuperacao:
            _registrar_falha_2fa(con, usuario_id)
            con.commit()
            return False
        if contador is not None:
            con.execute("UPDATE usuarios SET totp_ultimo_contador = ? "
                        "WHERE id = ?", (contador, usuario_id))
        if recuperacao:
            con.execute("UPDATE codigos_recuperacao SET usado_em = ? "
                        "WHERE id = ?", (time.time(), recuperacao["id"]))
        _limpar_falhas_2fa(con, usuario_id)
        con.commit()
        return True
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


def email_do_token_email(token, tipo):
    """E-mail dono de um token válido, SEM consumir: o reset usa para
    recusar senha igual/derivada do e-mail antes de gastar o token."""
    if not token:
        return None
    con = conectar()
    try:
        linha = con.execute(
            "SELECT u.email FROM tokens_email t "
            "JOIN usuarios u ON u.id = t.usuario_id "
            "WHERE t.token_hash = ? AND t.tipo = ? "
            "AND t.usado_em IS NULL AND t.expira_em > ?",
            (_hash_token(token), tipo, time.time())).fetchone()
        return linha["email"] if linha else None
    finally:
        con.close()


def conta_por_email(email):
    """(id, email_confirmado) ou None. Uso interno dos fluxos de
    e-mail; quem chama responde genérico para não enumerar contas."""
    con = conectar()
    try:
        linha = con.execute(
            "SELECT id, email_confirmado, criada_sem_provedor "
            "FROM usuarios WHERE email = ?", (email,)).fetchone()
        if not linha:
            return None
        return {"id": linha["id"],
                "email_confirmado": bool(linha["email_confirmado"]),
                "criada_sem_provedor": bool(linha["criada_sem_provedor"])}
    finally:
        con.close()


def purgar_contas_nao_confirmadas(dias=7):
    """Com provedor de e-mail ligado, conta que nunca confirmou em
    7 dias é lixo/spam (não consegue nem logar): apaga e libera o
    e-mail. Retorna quantas caíram. Contas antigas (confirmadas por
    migração) nunca entram aqui."""
    con = conectar()
    try:
        cur = con.execute(
            "DELETE FROM usuarios WHERE email_confirmado = 0 "
            "AND criado_em < ?", (time.time() - dias * 86400,))
        con.commit()
        return cur.rowcount
    finally:
        con.close()


# ---------- rate limit persistente (baldes sensíveis) ----------
# Login/cadastro/e-mail contam no SQLite: restart do app não zera o
# freio e réplicas com o mesmo volume compartilham a contagem. Baldes
# de volume alto (geral/sprite) ficam em memória (seguranca.py).
# A chave (IP) vai hasheada: o banco não vira lista de IPs.

def rate_limit_permitido(balde, chave, maximo, janela_segundos):
    """(permitido, segundos até liberar). Janela deslizante no banco."""
    chave_hash = hashlib.sha256(f"{balde}:{chave}".encode()).hexdigest()
    agora = time.time()
    con = conectar()
    try:
        con.execute("BEGIN IMMEDIATE")
        con.execute("DELETE FROM rate_limit WHERE balde = ? AND instante <= ?",
                    (balde, agora - janela_segundos))
        linhas = con.execute(
            "SELECT instante FROM rate_limit WHERE balde = ? "
            "AND chave_hash = ? ORDER BY instante",
            (balde, chave_hash)).fetchall()
        if len(linhas) >= maximo:
            espera = max(1, int(linhas[0]["instante"] + janela_segundos
                                - agora) + 1)
            con.commit()
            return False, espera
        con.execute("INSERT INTO rate_limit (balde, chave_hash, instante) "
                    "VALUES (?, ?, ?)", (balde, chave_hash, agora))
        con.commit()
        return True, 0
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


def limpar_rate_limit():
    """Para testes."""
    con = conectar()
    try:
        con.execute("DELETE FROM rate_limit")
        con.commit()
    finally:
        con.close()
