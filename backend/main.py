"""PokeGG — meta, counter e time do Pokémon Champions em 30 segundos.

Fan app gratuito, sem afiliação com Nintendo/Creatures/GAME FREAK.
Login + times salvos: ver auth.py. Segurança: ver seguranca.py.
Rodar: uvicorn backend.main:app --reload  (da raiz do repo)
"""
import json
import logging
import os
import sys
from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, HTTPException, Path as PathParam
from fastapi import Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

sys.path.insert(0, str(Path(__file__).parent))
import auth  # noqa: E402
import email_envio  # noqa: E402
import pokedex  # noqa: E402
from logic import TIPOS_PT, analisar_time, counters, guia_30s, resumo_defensivo  # noqa: E402
from pokedex import Pokedex  # noqa: E402
import seguranca  # noqa: E402
from seguranca import LimiteCorpoMiddleware, SegurancaMiddleware  # noqa: E402

BASE = Path(__file__).parent
FRONT = BASE.parent / "frontend"
log = logging.getLogger("pokegg.main")
dex = Pokedex()
# Sem /docs público: Swagger carregaria script de CDN (a CSP barra) e
# expõe a API à toa; a API é consumida só pelo próprio front.
app = FastAPI(title="PokeGG", docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(GZipMiddleware, minimum_size=1024)
app.add_middleware(LimiteCorpoMiddleware)
app.add_middleware(SegurancaMiddleware)  # por fora: headers até no 413


@app.exception_handler(RequestValidationError)
async def validacao_sem_eco(request: Request, exc: RequestValidationError):
    # O 422 padrão do FastAPI ecoa o `input` — inclusive a senha digitada,
    # que pode parar em log/proxy. Devolve só tipo/campo/mensagem.
    erros = [{"type": e.get("type"), "loc": e.get("loc"), "msg": e.get("msg")}
             for e in exc.errors()]
    return JSONResponse({"detail": erros}, status_code=422)

@app.exception_handler(auth.SobrecargaAuth)
async def sobrecarga_auth(request: Request, exc: auth.SobrecargaAuth):
    # Teto de hashes Argon2 simultâneos (auth.py): fila cheia vira 429.
    return JSONResponse(
        {"detail": "Muitas tentativas ao mesmo tempo. Tenta de novo em instantes."},
        status_code=429, headers={"Retry-After": "5"})


NAO_ENCONTRADO = "Pokémon não encontrado na Regulation M-D"


def _sprite_local(poke):
    # Arte servida pelo próprio backend (cache em /api/sprite): não depende
    # de raw.githubusercontent.com no navegador do visitante. Todo Pokémon
    # do roster tem id; se a arte não existir, o endpoint dá 404 e o front
    # cai para o placeholder.
    return f"/api/sprite/{poke['id']}.png" if poke and poke.get("id") else None


def _com_pt(poke):
    return {**poke, "sprite": _sprite_local(poke),
            "tipos_pt": [TIPOS_PT.get(t, t) for t in poke["tipos"]]}


# ---------- meta / pokédex (público, sem login) ----------

_meta_cache = {"mtime": None, "dados": None}


def _ler_meta():
    caminho = BASE / "meta.json"
    mtime = caminho.stat().st_mtime
    if _meta_cache["mtime"] != mtime:
        _meta_cache.update(mtime=mtime,
                           dados=json.loads(caminho.read_text(encoding="utf-8")))
    return _meta_cache["dados"]


def _pct_valido(valor):
    return valor is None or (isinstance(valor, (int, float))
                             and 0 <= valor <= 100)


@app.get("/api/meta")
def meta():
    dados = _ler_meta()
    roster = set(dex.roster())
    entradas, vistos = [], set()
    for entrada in dados.get("entradas", []):
        nome = entrada.get("nome")
        # Entrada fora do roster, duplicada ou com número impossível não
        # vai para a página: meta curado errado é pior que meta curto.
        if (nome not in roster or nome in vistos
                or not _pct_valido(entrada.get("uso_pct"))
                or not _pct_valido(entrada.get("win_pct"))
                or (entrada.get("uso_pct") is None)
                != (entrada.get("leitura") is None)):
            log.warning("entrada de meta ignorada: %r", nome)
            continue
        vistos.add(nome)
        poke = dex.um(nome)
        entradas.append({**entrada,
                         "id": poke["id"] if poke else None,
                         "tipos_pt": [TIPOS_PT.get(t, t) for t in poke["tipos"]]
                         if poke else [],
                         "sprite": _sprite_local(poke),
                         "sem_leitura": entrada.get("uso_pct") is None})
    # Maior uso primeiro; sem leitura (null) por último — 0% é leitura válida.
    entradas.sort(key=lambda e: (e["uso_pct"] is None, -(e["uso_pct"] or 0)))
    return {**dados, "entradas": entradas}


@app.get("/api/pokemon")
def listar(q: str = Query("", max_length=40)):
    encontrados = dex.buscar(q)
    return {"total": len(encontrados),
            "pokemon": [_com_pt(p) for p in encontrados]}


@app.get("/api/pokemon/{nome}")
def detalhe(nome: str):
    poke = dex.um(nome) if len(nome) <= 40 else None
    if not poke:
        raise HTTPException(404, NAO_ENCONTRADO)
    chart = dex.chart()
    return {**_com_pt(poke), "defesa": resumo_defensivo(poke["tipos"], chart),
            "guia_30s": guia_30s(poke, chart)}


@app.get("/api/counter/{nome}")
def counter(nome: str):
    alvo = dex.um(nome) if len(nome) <= 40 else None
    if not alvo:
        raise HTTPException(404, NAO_ENCONTRADO)
    resultado = counters(alvo, dex.todos(), dex.chart())
    for c in resultado:
        c["sprite"] = _sprite_local(c)
    return {"alvo": _com_pt(alvo),
            "counters": resultado,
            "nota": "Leitura por tipo, velocidade e ataque base. Não é dado de batalha do jogo."}


NomePoke = Annotated[str, Field(min_length=1, max_length=40)]


class TimeIn(BaseModel):
    nomes: list[NomePoke] = Field(min_length=1, max_length=6)


def _resolver_time(nomes):
    """Resolve para o Pokémon canônico do roster; repetido é 422."""
    time, vistos = [], set()
    for nome in nomes:
        poke = dex.um(nome)
        if not poke:
            raise HTTPException(404, f"{NAO_ENCONTRADO}: {nome.strip()}")
        if poke["nome"] in vistos:
            raise HTTPException(422, "Time não pode repetir Pokémon")
        vistos.add(poke["nome"])
        time.append(poke)
    return time


@app.post("/api/time")
def time_analise(corpo: TimeIn):
    time = _resolver_time(corpo.nomes)
    return {"time": [_com_pt(p) for p in time],
            "analise": analisar_time(time, dex.chart())}


def _responder_sprite(poke_id, animado):
    # Só id de Pokémon do roster: id arbitrário não vira fetch externo
    # nem enche o disco de cache. Formas têm id > 10000, por isso a
    # whitelist é o roster, não uma faixa numérica.
    if poke_id not in dex.ids_roster():
        raise HTTPException(404, "Sprite não encontrado")
    resultado = pokedex.sprite_bytes(poke_id, animado=animado)
    if not resultado:
        raise HTTPException(404, "Sprite não encontrado")
    dados, media_type = resultado
    return Response(dados, media_type=media_type,
                    headers={"Cache-Control": "public, max-age=604800"})


@app.get("/api/sprite/{poke_id}.png")
def sprite(poke_id: int):
    """Arte oficial parada (cache em disco, fetch uma vez por id)."""
    return _responder_sprite(poke_id, animado=False)


@app.get("/api/sprite-animado/{poke_id}.gif")
def sprite_animado(poke_id: int):
    """Sprite animado estilo batalha; 404 -> front cai para a arte parada."""
    return _responder_sprite(poke_id, animado=True)


@app.get("/api/saude")
def saude():
    return dex.status()


# ---------- login / conta ----------

class CredenciaisIn(BaseModel):
    email: str = Field(max_length=254)
    senha: str = Field(min_length=8, max_length=128)


def _cookie_seguro():
    if os.environ.get("POKEGG_COOKIE_SECURE") == "1":
        return True
    if os.environ.get("POKEGG_COOKIE_SECURE") == "0":
        return False
    # Produção é HTTPS: secure por padrão, sem depender de lembrar da env.
    return seguranca.eh_producao()  # POKEGG_ENV=production ou Railway


def _nome_cookie():
    # __Host- (Secure + Path=/ + sem Domain) impede subdomínio irmão de
    # plantar/sobrescrever o cookie de sessão (cookie tossing). Em dev
    # HTTP o navegador recusaria __Host-, então lá vale o nome simples.
    # Trocar o nome invalida sessões antigas: todo mundo loga de novo
    # uma vez — preço certo pela proteção.
    return "__Host-pokegg_sessao" if _cookie_seguro() else auth.COOKIE


def _por_cookie(resposta, token):
    resposta.set_cookie(
        _nome_cookie(), token, max_age=auth.SESSAO_SEGUNDOS, path="/",
        httponly=True, samesite="lax", secure=_cookie_seguro())


def _apagar_cookie(resposta):
    for nome in {_nome_cookie(), auth.COOKIE}:
        resposta.delete_cookie(nome, path="/", httponly=True,
                               samesite="lax", secure=_cookie_seguro())


def _token(request):
    return request.cookies.get(_nome_cookie())


def _usuario_logado(request):
    usuario = auth.usuario_da_sessao(_token(request))
    if not usuario:
        raise HTTPException(401, "Faça login para continuar")
    return usuario


def _nova_sessao(resposta, request, usuario_id):
    _por_cookie(resposta, auth.criar_sessao(
        usuario_id, user_agent=request.headers.get("user-agent", "")))


def _validar_nova_senha(senha, email=""):
    if not senha.strip():
        raise HTTPException(422, "Senha não pode ser só espaços")
    fraca = auth.senha_fraca(senha, email)
    if fraca:
        raise HTTPException(422, fraca)


def _confirmar_senha(usuario, senha):
    """Step-up (trocar senha/excluir/2FA) com a mesma trava progressiva
    do login: sessão roubada não vira força bruta distribuída na senha."""
    if seguranca.login_bloqueado(usuario["email"]):
        raise HTTPException(429, "Muitas tentativas para essa conta. "
                                 "Espera alguns minutos e tenta de novo.")
    if auth.autenticar(usuario["email"], senha) != usuario["id"]:
        seguranca.registrar_falha_login(usuario["email"])
        raise HTTPException(401, "Senha incorreta.")
    seguranca.limpar_falhas_login(usuario["email"])


@app.post("/api/auth/cadastro", status_code=201)
def cadastro(corpo: CredenciaisIn, request: Request, resposta: Response):
    email = auth.normalizar_email(corpo.email)
    if not auth.email_valido(email):
        raise HTTPException(422, "E-mail inválido")
    _validar_nova_senha(corpo.senha, email)
    # Sem provedor de e-mail, conta nasce "confirmada" (não há como
    # confirmar); com provedor, nasce pendente e o link vai por e-mail.
    provedor = email_envio.configurado()
    usuario_id = auth.cadastrar(email, corpo.senha,
                                email_confirmado=not provedor)
    if usuario_id is None:
        # Genérico de propósito: não confirma se o e-mail já tem conta.
        raise HTTPException(409, "Não foi possível cadastrar com esses dados. "
                                 "Se já tiver conta, faça login.")
    if provedor:
        token = auth.criar_token_email(usuario_id, "confirmacao", 24 * 3600)
        if token:
            email_envio.enviar_confirmacao(email, token)
    _nova_sessao(resposta, request, usuario_id)
    return {"email": email, "email_confirmado": not provedor}


@app.post("/api/auth/login")
def login(corpo: CredenciaisIn, request: Request, resposta: Response):
    email = auth.normalizar_email(corpo.email)
    if seguranca.login_bloqueado(email):
        raise HTTPException(429, "Muitas tentativas para essa conta. "
                                 "Espera alguns minutos e tenta de novo.")
    dados = (auth.autenticar_completo(email, corpo.senha)
             if auth.email_valido(email) else None)
    if dados is None:
        seguranca.registrar_falha_login(email)
        raise HTTPException(401, "E-mail ou senha incorretos.")
    seguranca.limpar_falhas_login(email)
    if (os.environ.get("POKEGG_EXIGIR_EMAIL_CONFIRMADO") == "1"
            and not dados["email_confirmado"]):
        # Só depois da senha conferir: não vaza existência p/ terceiros.
        raise HTTPException(403, "Confirme seu e-mail pelo link que "
                                 "enviamos antes de entrar.")
    if dados["totp_ativo"]:
        # Senha ok, mas sessão só depois do código (desafio de 10 min).
        return {"precisa_2fa": True,
                "desafio": auth.criar_desafio_2fa(dados["id"])}
    _nova_sessao(resposta, request, dados["id"])
    return {"email": email, "email_confirmado": dados["email_confirmado"]}


class Login2faIn(BaseModel):
    desafio: str = Field(min_length=1, max_length=128)
    codigo: str = Field(min_length=1, max_length=32)


@app.post("/api/auth/login/2fa")
def login_2fa(corpo: Login2faIn, request: Request, resposta: Response):
    dono = auth.dados_do_desafio_2fa(corpo.desafio)
    if dono and seguranca.login_bloqueado(dono["email"]):
        raise HTTPException(429, "Muitas tentativas para essa conta. "
                                 "Espera alguns minutos e tenta de novo.")
    usuario_id = auth.consumir_desafio_2fa(corpo.desafio, corpo.codigo)
    if usuario_id is None:
        if dono:
            seguranca.registrar_falha_login(dono["email"])
        raise HTTPException(401, "Código inválido ou expirado. "
                                 "Entra de novo com e-mail e senha.")
    seguranca.limpar_falhas_login(dono["email"])
    _nova_sessao(resposta, request, usuario_id)
    return {"email": dono["email"]}


class TrocarSenhaIn(BaseModel):
    senha_atual: str = Field(min_length=1, max_length=128)
    nova_senha: str = Field(min_length=8, max_length=128)


@app.post("/api/auth/trocar-senha")
def trocar_senha(corpo: TrocarSenhaIn, request: Request, resposta: Response):
    usuario = _usuario_logado(request)
    _confirmar_senha(usuario, corpo.senha_atual)
    if corpo.nova_senha == corpo.senha_atual:
        raise HTTPException(422, "A nova senha precisa ser diferente da atual.")
    _validar_nova_senha(corpo.nova_senha, usuario["email"])
    auth.trocar_senha(usuario["id"], corpo.nova_senha)  # revoga sessões
    _nova_sessao(resposta, request, usuario["id"])
    return {"ok": True}


@app.post("/api/auth/sair-de-tudo")
def sair_de_tudo(request: Request, resposta: Response):
    usuario = _usuario_logado(request)
    auth.encerrar_todas_sessoes(usuario["id"])
    _apagar_cookie(resposta)
    return {"ok": True}


@app.get("/api/auth/sessoes")
def listar_sessoes(request: Request):
    usuario = _usuario_logado(request)
    return {"sessoes": auth.listar_sessoes(usuario["id"], _token(request))}


@app.delete("/api/auth/sessoes/{sessao_id}")
def revogar_sessao(sessao_id: str, request: Request, resposta: Response):
    usuario = _usuario_logado(request)
    revogou, era_atual = auth.revogar_sessao(
        usuario["id"], sessao_id, _token(request))
    if not revogou:
        raise HTTPException(404, "Sessão não encontrada")
    if era_atual:
        _apagar_cookie(resposta)
    return {"ok": True}


@app.get("/api/auth/exportar")
def exportar_dados(request: Request):
    # Portabilidade/acesso aos próprios dados (LGPD): conta, sessões e
    # times — nunca hash de senha, segredo TOTP ou token de sessão.
    usuario = _usuario_logado(request)
    conta = auth.dados_da_conta(usuario["id"]) or {}
    return {**conta,
            "sessoes": [{k: v for k, v in s.items() if k != "id"}
                        for s in auth.listar_sessoes(usuario["id"],
                                                     _token(request))],
            "times": auth.listar_times(usuario["id"])}


@app.post("/api/auth/logout")
def logout(request: Request, resposta: Response):
    auth.encerrar_sessao(_token(request))
    _apagar_cookie(resposta)
    return {"ok": True}


@app.get("/api/auth/eu")
def eu(request: Request):
    usuario = _usuario_logado(request)
    return {"email": usuario["email"],
            "email_confirmado": usuario["email_confirmado"],
            "dois_fatores_ativo": usuario["totp_ativo"]}


class ExcluirContaIn(BaseModel):
    senha: str = Field(min_length=1, max_length=128)


@app.delete("/api/auth/conta")
def excluir_conta(corpo: ExcluirContaIn, request: Request, resposta: Response):
    usuario = _usuario_logado(request)
    _confirmar_senha(usuario, corpo.senha)
    # Apaga sessões, times, tokens, desafios e códigos junto (cascade).
    auth.excluir_conta(usuario["id"])
    _apagar_cookie(resposta)
    return {"ok": True}


# ---------- 2FA TOTP opcional ----------

class SenhaIn(BaseModel):
    senha: str = Field(min_length=1, max_length=128)


class CodigoIn(BaseModel):
    codigo: str = Field(min_length=1, max_length=32)


class Desativar2faIn(BaseModel):
    senha: str = Field(min_length=1, max_length=128)
    codigo: str = Field(min_length=1, max_length=32)


@app.post("/api/auth/2fa/iniciar")
def iniciar_2fa(corpo: SenhaIn, request: Request):
    usuario = _usuario_logado(request)
    _confirmar_senha(usuario, corpo.senha)
    segredo = auth.iniciar_2fa(usuario["id"])
    if segredo is None:
        raise HTTPException(409, "O 2FA já está ativo nessa conta.")
    from urllib.parse import quote
    uri = (f"otpauth://totp/PokeGG:{quote(usuario['email'])}"
           f"?secret={segredo}&issuer=PokeGG&digits=6&period=30")
    return {"segredo": segredo, "otpauth": uri}


@app.post("/api/auth/2fa/confirmar")
def confirmar_2fa(corpo: CodigoIn, request: Request):
    usuario = _usuario_logado(request)
    if seguranca.login_bloqueado(usuario["email"]):
        raise HTTPException(429, "Muitas tentativas para essa conta. "
                                 "Espera alguns minutos e tenta de novo.")
    codigos = auth.confirmar_2fa(usuario["id"], corpo.codigo)
    if codigos is None:
        seguranca.registrar_falha_login(usuario["email"])
        raise HTTPException(401, "Código inválido. Confere o app "
                                 "autenticador e tenta de novo.")
    seguranca.limpar_falhas_login(usuario["email"])
    return {"ok": True, "codigos_recuperacao": codigos}


@app.post("/api/auth/2fa/desativar")
def desativar_2fa(corpo: Desativar2faIn, request: Request):
    usuario = _usuario_logado(request)
    _confirmar_senha(usuario, corpo.senha)
    if not auth.verificar_codigo_2fa(usuario["id"], corpo.codigo):
        seguranca.registrar_falha_login(usuario["email"])
        raise HTTPException(401, "Código inválido.")
    auth.desativar_2fa(usuario["id"])
    return {"ok": True}


# ---------- confirmação / recuperação por e-mail ----------

class EmailIn(BaseModel):
    email: str = Field(max_length=254)


class TokenIn(BaseModel):
    token: str = Field(min_length=1, max_length=128)


class RedefinirSenhaIn(BaseModel):
    token: str = Field(min_length=1, max_length=128)
    nova_senha: str = Field(min_length=8, max_length=128)


@app.post("/api/auth/recuperar-senha", status_code=202)
def recuperar_senha(corpo: EmailIn):
    # Resposta SEMPRE igual, exista ou não a conta / provedor: pedir
    # recuperação não enumera e-mails cadastrados.
    email = auth.normalizar_email(corpo.email)
    if auth.email_valido(email) and email_envio.configurado():
        usuario_id = auth.usuario_id_por_email(email)
        if usuario_id is not None:
            token = auth.criar_token_email(
                usuario_id, "recuperacao", 3600, cooldown_segundos=900)
            if token:
                email_envio.enviar_recuperacao(email, token)
    return {"ok": True,
            "detail": "Se esse e-mail tiver conta, o link de recuperação "
                      "chega em instantes."}


@app.post("/api/auth/redefinir-senha")
def redefinir_senha(corpo: RedefinirSenhaIn):
    _validar_nova_senha(corpo.nova_senha)
    usuario_id = auth.consumir_token_email(corpo.token, "recuperacao")
    if usuario_id is None:
        raise HTTPException(400, "Link inválido ou expirado. "
                                 "Pede um novo na página de recuperação.")
    auth.trocar_senha(usuario_id, corpo.nova_senha)  # revoga sessões
    auth.marcar_email_confirmado(usuario_id)  # quem abriu o link é o dono
    return {"ok": True}


@app.post("/api/auth/confirmar-email")
def confirmar_email(corpo: TokenIn):
    usuario_id = auth.consumir_token_email(corpo.token, "confirmacao")
    if usuario_id is None:
        raise HTTPException(400, "Link inválido ou expirado.")
    auth.marcar_email_confirmado(usuario_id)
    return {"ok": True}


@app.post("/api/auth/reenviar-confirmacao")
def reenviar_confirmacao(request: Request):
    usuario = _usuario_logado(request)
    if not usuario["email_confirmado"] and email_envio.configurado():
        token = auth.criar_token_email(
            usuario["id"], "confirmacao", 24 * 3600, cooldown_segundos=900)
        if token:
            email_envio.enviar_confirmacao(usuario["email"], token)
    return {"ok": True}


# ---------- times salvos (por usuário) ----------

class SalvarTimeIn(BaseModel):
    nome: str = Field(min_length=1, max_length=60)
    nomes: list[NomePoke] = Field(min_length=1, max_length=6)


@app.get("/api/times")
def listar_times(request: Request):
    usuario = _usuario_logado(request)
    return {"times": auth.listar_times(usuario["id"])}


@app.post("/api/times", status_code=201)
def salvar_time(corpo: SalvarTimeIn, request: Request):
    usuario = _usuario_logado(request)
    nome = corpo.nome.strip()
    if not nome or any(ord(c) < 32 or ord(c) == 127 for c in nome):
        raise HTTPException(422, "Dá um nome pro time")
    # Salva o nome canônico do roster ("Mr. Mime" -> "mr-mime"), para o
    # time salvo sempre reabrir no montador.
    nomes = [p["nome"] for p in _resolver_time(corpo.nomes)]
    salvo = auth.salvar_time(usuario["id"], nome, nomes)
    if salvo is None:
        raise HTTPException(409, f"Limite de {auth.MAX_TIMES_POR_USUARIO} times salvos")
    return salvo


IdTime = Annotated[int, PathParam(ge=1, le=2**63 - 1)]


@app.get("/api/times/{time_id}")
def obter_time(time_id: IdTime, request: Request):
    usuario = _usuario_logado(request)
    time = auth.obter_time(usuario["id"], time_id)
    if not time:  # de outro usuário também é 404: não vaza existência
        raise HTTPException(404, "Time não encontrado")
    return time


@app.delete("/api/times/{time_id}")
def excluir_time(time_id: IdTime, request: Request):
    usuario = _usuario_logado(request)
    if not auth.excluir_time(usuario["id"], time_id):
        raise HTTPException(404, "Time não encontrado")
    return {"ok": True}


@app.api_route("/api/{caminho:path}",
               methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
def api_nao_encontrada(caminho: str):
    """Rota /api desconhecida responde JSON, não a página estática."""
    return JSONResponse({"detail": "Rota não encontrada"}, status_code=404)


@app.get("/")
def home():
    return FileResponse(FRONT / "index.html")


app.mount("/", StaticFiles(directory=FRONT, html=True), name="front")
