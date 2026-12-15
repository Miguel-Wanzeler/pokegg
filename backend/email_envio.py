"""Envio de e-mail (confirmação/recuperação) pronto para provedor.

Sem credencial configurada, NADA é enviado e os fluxos respondem de
forma genérica (o site funciona igual, só sem confirmação/recuperação
por e-mail). Para ligar, defina no ambiente do servidor (Railway):

  POKEGG_PUBLIC_URL=https://pokegg-production.up.railway.app
  POKEGG_SMTP_HOST=smtp.provedor.example
  POKEGG_SMTP_PORT=587            (587 STARTTLS ou 465 com POKEGG_SMTP_SSL=1)
  POKEGG_SMTP_USER=...            (opcional se o relay não pede login)
  POKEGG_SMTP_PASSWORD=...        (segredo: só no ambiente, nunca no git)
  POKEGG_SMTP_FROM=PokeGG <conta@seudominio.example>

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


def _config():
    host = os.environ.get("POKEGG_SMTP_HOST", "").strip()
    remetente = os.environ.get("POKEGG_SMTP_FROM", "").strip()
    publica = os.environ.get("POKEGG_PUBLIC_URL", "").strip().rstrip("/")
    usuario = os.environ.get("POKEGG_SMTP_USER", "").strip()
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
        porta = int(os.environ.get("POKEGG_SMTP_PORT", "587"))
    except ValueError:
        return None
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
