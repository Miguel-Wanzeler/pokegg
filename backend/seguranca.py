"""Headers de segurança + rate limiting em memória (padrão JungleGG).

Rate limit por IP, janela deslizante: API geral generosa, login/cadastro
restritos, sprite com balde próprio (uma grade de cards pede dezenas de
imagens de uma vez). Os baldes sensíveis (auth/cadastro/e-mail) contam
no SQLite (auth.rate_limit_permitido): restart não zera o freio e
réplicas no mesmo volume compartilham; geral/sprite, de volume alto,
ficam em memória por instância. Cadastro tem ainda teto GLOBAL por
hora (anti-spam de contas distribuído). Limites configuráveis por env.

Atrás de proxy (Railway), request.client é o proxy: sem confiar nos
headers do edge todos os visitantes dividiriam o mesmo balde e o login
travaria para todo mundo. A confiança liga com POKEGG_TRUST_PROXY=1 ou
automaticamente no Railway (RAILWAY_ENVIRONMENT/RAILWAY_PUBLIC_DOMAIN).
O edge público do Railway SOBRESCREVE X-Real-IP e X-Forwarded-For (o
valor do cliente é substituído, não acrescentado) e recomenda
X-Real-IP para rate limit; o X-Forwarded-For pode ter hops internos
depois do cliente, por isso o último IP NÃO é o visitante. Usamos
X-Real-IP e, na falta, o PRIMEIRO IP do X-Forwarded-For. Ressalva:
tráfego pela rede privada (*.railway.internal) ou TCP proxy não passa
pelo edge e pode forjar esses headers — só serviços confiáveis podem
estar no mesmo ambiente Railway, e TCP proxy deve ficar desligado.
Fora do Railway, POKEGG_TRUST_PROXY=1 só vale se o proxy sobrescrever
X-Real-IP/X-Forwarded-For e o app só for alcançável por ele.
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

# Cloudflare Web Analytics (beacon oficial): script e envio liberados
# só nos hosts exatos, sem wildcard.
CSP = ("default-src 'self'; "
       "script-src 'self' https://static.cloudflareinsights.com/beacon.min.js; "
       "style-src 'self'; "
       "img-src 'self' data:; "
       "connect-src 'self' https://cloudflareinsights.com; "
       "font-src 'self'; object-src 'none'; "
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
    "email": (_limite("POKEGG_RL_EMAIL", 5), 3600),  # pedir e-mail (recuperar/reenviar)
    "sprite": (_limite("POKEGG_RL_SPRITE", 900), 60),
}
_janelas = defaultdict(deque)
_chamadas = 0


# Espelho de auth._SINAIS_PRODUCAO (sem importar auth aqui para não
# acoplar o middleware): Railway e outros PaaS contam como produção.
_SINAIS_PRODUCAO = (
    "RAILWAY_ENVIRONMENT", "RAILWAY_PUBLIC_DOMAIN", "RAILWAY_PROJECT_ID",
    "RENDER", "RENDER_EXTERNAL_URL", "FLY_APP_NAME", "DYNO",
    "VERCEL", "VERCEL_ENV", "KOYEB_APP_NAME", "AZURE_APP_SERVICE",
    "WEBSITE_INSTANCE_ID", "K_SERVICE", "GOOGLE_CLOUD_PROJECT",
    "ECS_CONTAINER_METADATA_URI",
)


def eh_producao():
    """Produção = POKEGG_ENV=production ou hospedagem detectada.
    Cookie Secure e exigência de segredo de sessão não dependem de
    lembrar de cada env manual no deploy, no Railway ou fora dele.
    (Confiança no proxy continua só Railway/explícita: cada PaaS tem
    header próprio, ver ip_do_cliente.)"""
    if os.environ.get("POKEGG_ENV") == "production":
        return True
    return any(os.environ.get(sinal) for sinal in _SINAIS_PRODUCAO)


def _balde(caminho):
    if caminho in ("/api/auth/login", "/api/auth/login/2fa",
                   "/api/auth/conta", "/api/auth/trocar-senha",
                   "/api/auth/sair-de-tudo", "/api/auth/redefinir-senha",
                   "/api/auth/confirmar-email") or caminho.startswith(
            "/api/auth/2fa/"):
        return "auth"  # confirmar senha/código / revogar sessões: mesmo freio
    if caminho in ("/api/auth/recuperar-senha",
                   "/api/auth/reenviar-confirmacao"):
        return "email"  # cada pedido pode gerar um e-mail: freio próprio
    if caminho == "/api/auth/cadastro":
        return "cadastro"
    if caminho.startswith(("/api/sprite/", "/api/sprite-animado/")):
        return "sprite"
    return "geral"


_BALDES_PERSISTENTES = {"auth", "cadastro", "email"}


def _permitido(chave, balde):
    """(permitido, segundos até liberar). Balde sensível conta no
    SQLite; se o banco falhar, cai para a memória (freio degradado
    é melhor que site fora do ar ou sem freio nenhum)."""
    if balde in _BALDES_PERSISTENTES:
        try:
            import auth  # tardio: auth não importa seguranca
            maximo, janela = LIMITES[balde]
            # Limite por IP PRIMEIRO (revisão 2026-12-21): só quem
            # passa no teto do próprio IP consome o teto global.
            # Antes o global era consumido antes, e um IP só queimava
            # as 100 vagas/hora com pedidos que o limite dele (10/h)
            # já barraria — DoS de cadastro para todo mundo.
            ok, espera = auth.rate_limit_permitido(balde, chave, maximo, janela)
            if not ok or balde != "cadastro":
                return ok, espera
            # Teto global anti-spam: botnet trocando de IP não cria
            # conta sem parar (conta sem e-mail confirmado nem loga
            # quando há provedor; isto limita o resto). Um IP só
            # consome no máximo o teto dele do global.
            return auth.rate_limit_permitido(
                "cadastro_global", "global",
                _limite("POKEGG_RL_CADASTRO_GLOBAL", 100), 3600)
        except Exception:
            log.exception("rate limit persistente falhou; usando memória")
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
        # Barrado pelo IP: NÃO consome o global (mesma ordem do banco).
        return False, max(1, int(fila[0] + janela - agora) + 1)
    fila.append(agora)
    if balde == "cadastro":
        # Fallback em memória mantém o teto global, consumido só
        # depois do limite por IP passar.
        global_maximo = _limite("POKEGG_RL_CADASTRO_GLOBAL", 100)
        fila_global = _janelas[("cadastro_global", "global")]
        while fila_global and fila_global[0] <= agora - 3600:
            fila_global.popleft()
        if len(fila_global) >= global_maximo:
            return False, max(1, int(fila_global[0] + 3600 - agora) + 1)
        fila_global.append(agora)
    return True, 0


def _podar(agora):
    for chave in list(_janelas):
        fila = _janelas[chave]
        janela = 3600 if chave[0] == "cadastro_global" else LIMITES[chave[0]][1]
        while fila and fila[0] <= agora - janela:
            fila.popleft()
        if not fila:
            del _janelas[chave]


def limpar_rate_limit():
    """Para testes: zera só o rate limit (memória + banco), sem
    mexer na trava por conta — simula IPs novos/tempo passando."""
    _janelas.clear()
    try:
        import auth
        auth.limpar_rate_limit()
    except Exception:
        pass


def limpar_janelas():
    """Para testes: zera o rate limiting e a trava por conta."""
    limpar_rate_limit()
    _falhas_par.clear()
    _bloqueio_par.clear()
    _falhas_conta.clear()
    _bloqueio_conta.clear()


# Trava progressiva de senha em duas camadas (anti força-bruta sem
# virar DoS fácil contra a vítima):
# 1) par (conta, IP): 10 falhas/15min -> aquele IP pausa 15min para
#    aquela conta. Atacante de um IP só não tranca a vítima, que entra
#    do IP dela normalmente.
# 2) conta inteira: 50 falhas/1h somando todos os IPs -> pausa geral
#    de 15min. Credential stuffing distribuído encontra teto, mas
#    trancar a vítima custa 50 tentativas/hora ao atacante (e login
#    certo da vítima zera a contagem).
# Chaves são hashes (vale exista ou não a conta: não vaza existência).
# A trava do 2FA é outra, acumulada no banco (auth.py): senha certa
# não a zera.
_falhas_par = defaultdict(deque)
_bloqueio_par = {}
_falhas_conta = defaultdict(deque)
_bloqueio_conta = {}


def _chave_conta(email):
    return hashlib.sha256(email.encode()).hexdigest()


def _chave_par(email, ip):
    return hashlib.sha256(f"{email}\n{ip}".encode()).hexdigest()


def login_bloqueado(email, ip=""):
    agora = time.monotonic()
    if _bloqueio_conta.get(_chave_conta(email), 0) > agora:
        return True
    return bool(ip) and _bloqueio_par.get(_chave_par(email, ip), 0) > agora


def _podar_falhas(agora):
    if len(_falhas_par) + len(_falhas_conta) <= 10000:
        return
    for mapa, bloqueios in ((_falhas_par, _bloqueio_par),
                            (_falhas_conta, _bloqueio_conta)):
        for velha in [k for k, f in mapa.items()
                      if not f or f[-1] < agora - 3600]:
            del mapa[velha]
            bloqueios.pop(velha, None)


def registrar_falha_login(email, ip=""):
    agora = time.monotonic()
    _podar_falhas(agora)
    if ip:
        chave = _chave_par(email, ip)
        fila = _falhas_par[chave]
        while fila and fila[0] < agora - 900:
            fila.popleft()
        fila.append(agora)
        if len(fila) >= 10:  # 10 falhas/15min do mesmo IP p/ a conta
            _bloqueio_par[chave] = agora + 900
            fila.clear()
    chave_conta = _chave_conta(email)
    fila_conta = _falhas_conta[chave_conta]
    while fila_conta and fila_conta[0] < agora - 3600:
        fila_conta.popleft()
    fila_conta.append(agora)
    if len(fila_conta) >= 50:  # teto distribuído por conta
        _bloqueio_conta[chave_conta] = agora + 900
        fila_conta.clear()


def limpar_falhas_login(email, ip=""):
    """Senha certa zera par e conta (a vítima se destranca entrando).
    NÃO mexe na trava 2FA do banco: ela só zera com código certo."""
    if ip:
        chave = _chave_par(email, ip)
        _falhas_par.pop(chave, None)
        _bloqueio_par.pop(chave, None)
    chave_conta = _chave_conta(email)
    _falhas_conta.pop(chave_conta, None)
    _bloqueio_conta.pop(chave_conta, None)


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
    """IP real p/ rate limit. Com proxy confiável: X-Real-IP (o edge do
    Railway sobrescreve e recomenda p/ isto), senão o primeiro IP do
    X-Forwarded-For (hops seguintes são internos do proxy). Sem
    confiança, header nenhum vale: é o IP da conexão."""
    if os.environ.get("POKEGG_TRUST_PROXY") == "1" or (
            os.environ.get("POKEGG_TRUST_PROXY") != "0"
            and (os.environ.get("RAILWAY_ENVIRONMENT")
                 or os.environ.get("RAILWAY_PUBLIC_DOMAIN"))):
        candidatos = [request.headers.get("x-real-ip", "")]
        encaminhado = request.headers.get("x-forwarded-for", "")
        if encaminhado:
            candidatos.append(encaminhado.split(",", 1)[0])
        for candidato in candidatos:
            try:
                return str(ipaddress.ip_address(candidato.strip()))
            except ValueError:
                continue
    return request.client.host if request.client else "desconhecido"


class SegurancaMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        caminho = request.url.path
        # CSRF (cookie SameSite=Lax é a 1ª barreira; isto é a 2ª/3ª):
        # - Origin de outro host: recusa (pega até subdomínio irmão,
        #   que SameSite=Lax pode tratar como same-site);
        # - Sec-Fetch-Site cross-site/same-site: recusa mesmo sem Origin;
        # - corpo em /api/ só como JSON: form simples de outro site não
        #   consegue mandar application/json sem preflight CORS (que
        #   não liberamos), então login-CSRF por form morre aqui.
        if request.method in ("POST", "PUT", "PATCH", "DELETE"):
            origem = request.headers.get("origin")
            fetch_site = request.headers.get("sec-fetch-site", "")
            if (origem and urlparse(origem).netloc
                    != request.headers.get("host", "")) or fetch_site in (
                    "cross-site", "same-site"):
                return self._com_headers(
                    JSONResponse({"detail": "Origem não permitida"}, status_code=403),
                    caminho)
            if caminho.startswith("/api/") and (
                    request.headers.get("content-length", "0") not in ("", "0")
                    or "transfer-encoding" in request.headers):
                tipo = request.headers.get("content-type", "").split(";")[0].strip()
                if tipo != "application/json":
                    return self._com_headers(
                        JSONResponse({"detail": "Content-Type deve ser application/json"},
                                     status_code=415), caminho)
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
            # Imagem de terceiro aberta direto na aba: sandbox total,
            # mesmo se um dia o arquivo for um poliglota HTML/imagem.
            h["Content-Security-Policy"] = "default-src 'none'; sandbox"
        elif caminho.startswith("/api/"):
            h["Cache-Control"] = "no-store"
        else:
            h["Cache-Control"] = "no-cache"
        return resposta
