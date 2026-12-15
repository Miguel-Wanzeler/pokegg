"""Headers de segurança + rate limiting em memória (padrão JungleGG).

Rate limit por IP, janela deslizante: API geral generosa, login/cadastro
restritos, sprite com balde próprio (uma grade de cards pede dezenas de
imagens de uma vez). Em memória e por instância — várias réplicas
pediriam edge/Redis. Limites configuráveis por env.

Atrás de proxy (Railway), request.client é o proxy: sem confiar no
X-Forwarded-For todos os visitantes dividiriam o mesmo balde e o login
travaria para todo mundo. A confiança liga com POKEGG_TRUST_PROXY=1 ou
automaticamente no Railway (RAILWAY_ENVIRONMENT/RAILWAY_PUBLIC_DOMAIN,
onde o edge é a única entrada); vale o ÚLTIMO IP do X-Forwarded-For (o
que o proxy da borda acrescentou; o cliente não forja esse último salto).
Fora disso, só ligue se o app só for alcançável pelo proxy.
"""
import hashlib
import ipaddress
import logging
import os
import time
from collections import defaultdict, deque
from urllib.parse import urlparse

from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

log = logging.getLogger("pokegg.seguranca")

CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; "
       "img-src 'self' data:; "
       "connect-src 'self'; font-src 'self'; object-src 'none'; "
       "base-uri 'self'; frame-ancestors 'none'; form-action 'self'")


def _limite(env, padrao):
    try:
        return max(1, int(os.environ.get(env, padrao)))
    except ValueError:
        return padrao


# (máx. requisições, janela em segundos) por balde.
LIMITES = {
    "geral": (_limite("POKEGG_RL_GERAL", 180), 60),
    "auth": (_limite("POKEGG_RL_AUTH", 10), 300),
    "cadastro": (_limite("POKEGG_RL_CADASTRO", 10), 3600),
    "sprite": (_limite("POKEGG_RL_SPRITE", 900), 60),
}
_janelas = defaultdict(deque)
_chamadas = 0


def eh_producao():
    """Produção = POKEGG_ENV=production ou ambiente Railway detectado.
    Cookie Secure, confiança no proxy e exigência de segredo de sessão
    não dependem de lembrar de cada env manual no deploy."""
    return (os.environ.get("POKEGG_ENV") == "production"
            or bool(os.environ.get("RAILWAY_ENVIRONMENT")
                    or os.environ.get("RAILWAY_PUBLIC_DOMAIN")))


def _balde(caminho):
    if caminho in ("/api/auth/login", "/api/auth/conta",
                   "/api/auth/trocar-senha", "/api/auth/sair-de-tudo"):
        return "auth"  # confirmar senha / revogar sessões: mesmo freio
    if caminho == "/api/auth/cadastro":
        return "cadastro"
    if caminho.startswith(("/api/sprite/", "/api/sprite-animado/")):
        return "sprite"
    return "geral"


def _permitido(chave, balde):
    """(permitido, segundos até liberar)."""
    global _chamadas
    maximo, janela = LIMITES[balde]
    agora = time.monotonic()
    _chamadas += 1
    if _chamadas % 1000 == 0:
        _podar(agora)  # IP que nunca volta não fica na memória para sempre
    fila = _janelas[(balde, chave)]
    while fila and fila[0] <= agora - janela:
        fila.popleft()
    if len(fila) >= maximo:
        return False, max(1, int(fila[0] + janela - agora) + 1)
    fila.append(agora)
    return True, 0


def _podar(agora):
    for chave in list(_janelas):
        fila = _janelas[chave]
        janela = LIMITES[chave[0]][1]
        while fila and fila[0] <= agora - janela:
            fila.popleft()
        if not fila:
            del _janelas[chave]


def limpar_janelas():
    """Para testes: zera o rate limiting e a trava por conta."""
    _janelas.clear()
    _falhas_login.clear()
    _bloqueio_login.clear()


# Trava progressiva por conta (além do limite por IP): credential stuffing
# distribuído encontra barreira mesmo trocando de IP. Chave = hash do
# e-mail digitado (vale exista ou não a conta: não vaza existência).
_falhas_login = defaultdict(deque)
_bloqueio_login = {}


def _chave_conta(email):
    return hashlib.sha256(email.encode()).hexdigest()


def login_bloqueado(email):
    return _bloqueio_login.get(_chave_conta(email), 0) > time.monotonic()


def registrar_falha_login(email):
    chave = _chave_conta(email)
    agora = time.monotonic()
    if len(_falhas_login) > 10000:  # poda p/ não acumular memória
        for velha in [k for k, f in _falhas_login.items()
                      if not f or f[-1] < agora - 3600]:
            del _falhas_login[velha]
            _bloqueio_login.pop(velha, None)
    fila = _falhas_login[chave]
    while fila and fila[0] < agora - 900:
        fila.popleft()
    fila.append(agora)
    if len(fila) >= 10:  # 10 falhas/15min -> pausa de 5min p/ essa conta
        _bloqueio_login[chave] = agora + 300
        fila.clear()


def limpar_falhas_login(email):
    chave = _chave_conta(email)
    _falhas_login.pop(chave, None)
    _bloqueio_login.pop(chave, None)


class LimiteCorpoMiddleware:
    """Teto de tamanho do corpo (413): sem isto, o Starlette lê tudo em
    memória. Conta os bytes de verdade (Content-Length pode faltar)."""

    LIMITE = 262_144  # maior payload legítimo é um time de 6 nomes

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope.get("method") not in (
                "POST", "PUT", "PATCH", "DELETE"):
            return await self.app(scope, receive, send)
        corpo, total, mais = b"", 0, True
        while mais:
            mensagem = await receive()
            if mensagem["type"] == "http.disconnect":
                return
            pedaco = mensagem.get("body", b"")
            total += len(pedaco)
            if total > self.LIMITE:
                resposta = JSONResponse(
                    {"detail": "Pedido grande demais."}, status_code=413)
                return await resposta(scope, receive, send)
            corpo += pedaco
            mais = mensagem.get("more_body", False)

        async def replay():
            return {"type": "http.request", "body": corpo, "more_body": False}

        return await self.app(scope, replay, send)


def ip_do_cliente(request):
    if os.environ.get("POKEGG_TRUST_PROXY") == "1" or (
            os.environ.get("POKEGG_TRUST_PROXY") != "0"
            and (os.environ.get("RAILWAY_ENVIRONMENT")
                 or os.environ.get("RAILWAY_PUBLIC_DOMAIN"))):
        encaminhado = request.headers.get("x-forwarded-for", "")
        if encaminhado:
            ultimo = encaminhado.rsplit(",", 1)[-1].strip()
            try:
                return str(ipaddress.ip_address(ultimo))
            except ValueError:
                pass
    return request.client.host if request.client else "desconhecido"


class SegurancaMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        caminho = request.url.path
        # CSRF: POST/DELETE com Origin de outro host é recusado
        # (cookie SameSite=Lax é a primeira barreira; isto é a segunda).
        if request.method in ("POST", "PUT", "PATCH", "DELETE"):
            origem = request.headers.get("origin")
            if origem and urlparse(origem).netloc != request.headers.get("host", ""):
                return self._com_headers(
                    JSONResponse({"detail": "Origem não permitida"}, status_code=403),
                    caminho)
        if caminho.startswith("/api/"):
            permitido, espera = _permitido(ip_do_cliente(request),
                                           _balde(caminho))
            if not permitido:
                resposta = JSONResponse(
                    {"detail": "Muitas requisições. Tenta de novo em instantes."},
                    status_code=429)
                resposta.headers["Retry-After"] = str(espera)
                return self._com_headers(resposta, caminho)
        try:
            resposta = await call_next(request)
        except Exception:
            # Erro honesto em JSON (o front mostra o detail), com headers,
            # sem vazar traceback para o visitante.
            log.exception("erro não tratado em %s %s", request.method, caminho)
            resposta = JSONResponse(
                {"detail": "Erro interno. Tenta de novo em instantes."},
                status_code=500)
        return self._com_headers(resposta, caminho)

    @staticmethod
    def _com_headers(resposta, caminho):
        h = resposta.headers
        h["Content-Security-Policy"] = CSP
        h["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        h["Cross-Origin-Opener-Policy"] = "same-origin"
        h["Cross-Origin-Resource-Policy"] = "same-origin"
        h["X-Content-Type-Options"] = "nosniff"
        h["X-Frame-Options"] = "DENY"
        h["Referrer-Policy"] = "strict-origin-when-cross-origin"
        h["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        if caminho.startswith(("/api/sprite/", "/api/sprite-animado/")):
            h.setdefault("Cache-Control", "public, max-age=604800")
        elif caminho.startswith("/api/"):
            h["Cache-Control"] = "no-store"
        else:
            h["Cache-Control"] = "no-cache"
        return resposta
