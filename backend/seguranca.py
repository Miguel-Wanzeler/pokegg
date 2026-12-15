"""Headers de segurança + rate limiting em memória (padrão JungleGG).

Rate limit por IP, janela deslizante: API geral generosa, login/cadastro
restritos. Em memória e por instância — várias réplicas pediriam edge/Redis.
Limites configuráveis por env (útil para testes e ajuste em produção).
"""
import os
import time
from collections import defaultdict, deque
from urllib.parse import urlparse

from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; "
       "img-src 'self' data:; "
       "connect-src 'self'; font-src 'self'; object-src 'none'; "
       "base-uri 'self'; frame-ancestors 'none'; form-action 'self'")

# (máx. requisições, janela em segundos) por balde.
LIMITES = {
    "geral": (int(os.environ.get("POKEGG_RL_GERAL", 180)), 60),
    "auth": (int(os.environ.get("POKEGG_RL_AUTH", 10)), 300),
    "cadastro": (int(os.environ.get("POKEGG_RL_CADASTRO", 10)), 3600),
}
_janelas = defaultdict(deque)


def _balde(caminho):
    if caminho == "/api/auth/login":
        return "auth"
    if caminho == "/api/auth/cadastro":
        return "cadastro"
    return "geral"


def _permitido(chave, balde):
    maximo, janela = LIMITES[balde]
    agora = time.monotonic()
    fila = _janelas[(balde, chave)]
    while fila and fila[0] <= agora - janela:
        fila.popleft()
    if len(fila) >= maximo:
        return False
    fila.append(agora)
    return True


def limpar_janelas():
    """Para testes: zera o rate limiting."""
    _janelas.clear()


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
            ip = request.client.host if request.client else "desconhecido"
            if not _permitido(ip, _balde(caminho)):
                return self._com_headers(
                    JSONResponse({"detail": "Muitas requisições. Tenta de novo em instantes."},
                                 status_code=429), caminho)
        resposta = await call_next(request)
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
        if caminho.startswith("/api/sprite/"):
            h.setdefault("Cache-Control", "public, max-age=604800")
        elif caminho.startswith("/api/"):
            h["Cache-Control"] = "no-store"
        else:
            h["Cache-Control"] = "no-cache"
        return resposta
