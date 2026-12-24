"""Envio de e-mail (confirmação/recuperação) pronto para provedor.

Sem credencial configurada, NADA é enviado e nada é simulado: os
fluxos respondem de forma genérica e a conta nasce não confirmada
(mitigação honesta no cadastro/login, ver main.py). Para ligar com
provedor gratuito, o passo a passo do que o Miguel cadastra está em
docs/EMAIL.md. Resumo — preset preenche host/porta/usuário:

  POKEGG_EMAIL_PROVIDER=resend    (ou brevo; vazio = SMTP manual)
  POKEGG_PUBLIC_URL=https://pokegg-production.up.railway.app
  POKEGG_SMTP_PASSWORD=...        (Resend: API key; Brevo: SMTP key)
  POKEGG_SMTP_FROM=PokeGG <conta@seudominio.example>
  POKEGG_SMTP_USER=...            (Brevo: e-mail da conta; Resend: fixo)
  # SMTP manual (sem preset):
  POKEGG_SMTP_HOST=smtp.provedor.example
  POKEGG_SMTP_PORT=587            (587 STARTTLS ou 465 com POKEGG_SMTP_SSL=1)

Links levam o token no FRAGMENTO (#token=...), que o navegador não
manda ao servidor: token não cai em access log nem em Referer. A
página lê o fragmento, chama a API por POST e limpa a URL.
Logs aqui nunca incluem destinatário, token ou credencial.
"""
import logging
import os
import smtplib
import ssl
import threading
from email.message import EmailMessage
from urllib.parse import quote, urlparse

log = logging.getLogger("pokegg.email")


# Presets de provedores com plano gratuito (docs/EMAIL.md): só host,
# porta e usuário padrão — credencial e remetente continuam via env,
# e nenhum envio acontece sem eles.
_PRESETS = {
    "resend": {"host": "smtp.resend.com", "porta": 587, "usuario": "resend"},
    "brevo": {"host": "smtp-relay.brevo.com", "porta": 587, "usuario": ""},
}


def _config():
    preset = _PRESETS.get(
        os.environ.get("POKEGG_EMAIL_PROVIDER", "").strip().lower(), {})
    host = os.environ.get("POKEGG_SMTP_HOST", "").strip() or preset.get("host", "")
    remetente = os.environ.get("POKEGG_SMTP_FROM", "").strip()
    publica = os.environ.get("POKEGG_PUBLIC_URL", "").strip().rstrip("/")
    usuario = (os.environ.get("POKEGG_SMTP_USER", "").strip()
               or preset.get("usuario", ""))
    senha = os.environ.get("POKEGG_SMTP_PASSWORD", "")
    if not host or not remetente or not publica:
        return None
    partes = urlparse(publica)
    if partes.scheme != "https" and partes.hostname not in (
            "localhost", "127.0.0.1"):
        return None  # link de recuperação só em HTTPS (ou dev local)
    if usuario and not senha:
        return None
    try:
        porta = int(os.environ.get("POKEGG_SMTP_PORT", "")
                    or preset.get("porta", 587))
    except ValueError:
        return None
    if not 1 <= porta <= 65535:
        return None
    if preset and not senha:
        return None  # preset sem chave não é "configurado": não simula
    return {"host": host, "porta": porta, "remetente": remetente,
            "publica": publica, "usuario": usuario, "senha": senha,
            "ssl": os.environ.get("POKEGG_SMTP_SSL") == "1"}


def configurado():
    return _config() is not None


def _enviar_agora(cfg, destino, assunto, texto):
    msg = EmailMessage()
    msg["From"] = cfg["remetente"]
    msg["To"] = destino
    msg["Subject"] = assunto
    msg.set_content(texto)
    contexto = ssl.create_default_context()
    if cfg["ssl"]:
        servidor = smtplib.SMTP_SSL(cfg["host"], cfg["porta"],
                                    timeout=15, context=contexto)
    else:
        servidor = smtplib.SMTP(cfg["host"], cfg["porta"], timeout=15)
    with servidor:
        if not cfg["ssl"]:
            servidor.starttls(context=contexto)
        if cfg["usuario"]:
            servidor.login(cfg["usuario"], cfg["senha"])
        servidor.send_message(msg)


def _despachar(destino, assunto, texto):
    """Envia em thread: a resposta HTTP não espera o SMTP (nem vaza por
    timing se a conta existe). Falha vira log sem dado pessoal."""
    cfg = _config()
    if not cfg:
        return False

    def tarefa():
        try:
            _enviar_agora(cfg, destino, assunto, texto)
        except Exception as exc:  # sem destino/token no log
            log.warning("falha ao enviar e-mail transacional: %s",
                        type(exc).__name__)

    threading.Thread(target=tarefa, daemon=True,
                     name="pokegg-email").start()
    return True


def enviar_confirmacao(destino, token):
    cfg = _config()
    if not cfg:
        return False
    link = f"{cfg['publica']}/login.html#confirmar={quote(token)}"
    return _despachar(
        destino, "Confirme seu e-mail no PokeGG",
        "Oi! Confirme o e-mail da sua conta no PokeGG abrindo este link "
        f"(vale por 24 horas, uso único):\n\n{link}\n\n"
        "Se não foi você que criou a conta, ignore este e-mail.\n")


def enviar_recuperacao(destino, token):
    cfg = _config()
    if not cfg:
        return False
    link = f"{cfg['publica']}/recuperar.html#token={quote(token)}"
    return _despachar(
        destino, "Recuperação de senha do PokeGG",
        "Oi! Para definir uma nova senha no PokeGG, abra este link "
        f"(vale por 1 hora, uso único):\n\n{link}\n\n"
        "Trocar a senha encerra todas as sessões abertas. "
        "Se não foi você que pediu, ignore este e-mail — sua senha "
        "continua a mesma.\n")


def enviar_definir_senha_apos_confirmacao(destino, token):
    """Conta criada antes do provedor confirmou o e-mail: a senha
    antiga foi desativada (podia ser de quem cadastrou o e-mail de
    outra pessoa) e o dono cria a dele por este link. Diferente da
    recuperação comum, aqui NÃO vale dizer "ignore, senha continua
    a mesma" — ela já não vale."""
    cfg = _config()
    if not cfg:
        return False
    link = f"{cfg['publica']}/recuperar.html#token={quote(token)}"
    return _despachar(
        destino, "Crie sua senha nova no PokeGG",
        "Oi! Você confirmou o e-mail da sua conta no PokeGG.\n\n"
        "Como essa conta foi criada antes da confirmação por e-mail "
        "existir, por segurança a senha antiga foi desativada e "
        "todas as sessões foram encerradas. Para entrar, crie uma "
        "senha nova neste link (vale por 1 hora, uso único):\n\n"
        f"{link}\n\n"
        "Se o link vencer, peça outro em \"Esqueci minha senha\" "
        "na tela de entrar.\n")


def enviar_aviso_cadastro_existente(destino):
    """Cadastro tentado num e-mail que já tem conta: quem recebe o
    aviso é o DONO do e-mail, e a resposta HTTP é idêntica à de um
    cadastro novo (não enumera contas). Sem token: só orienta."""
    cfg = _config()
    if not cfg:
        return False
    return _despachar(
        destino, "Tentativa de cadastro no PokeGG com seu e-mail",
        "Oi! Alguém tentou criar uma conta no PokeGG com este e-mail, "
        "mas ele já tem conta — nenhuma conta nova foi criada e sua "
        "senha continua a mesma.\n\n"
        f"Se foi você e esqueceu a senha, recupere em: "
        f"{cfg['publica']}/recuperar.html\n"
        "Se não foi você, pode ignorar este e-mail.\n")
