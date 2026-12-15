"""PokeGG — meta, counter e time do Pokémon Champions em 30 segundos.

Fan app gratuito, sem afiliação com Nintendo/Creatures/GAME FREAK.
Login + times salvos: ver auth.py. Segurança: ver seguranca.py.
Rodar: uvicorn backend.main:app --reload  (da raiz do repo)
"""
import json
import os
import sys
from pathlib import Path

from fastapi import Cookie, FastAPI, HTTPException, Query, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

sys.path.insert(0, str(Path(__file__).parent))
import auth  # noqa: E402
from logic import TIPOS_PT, analisar_time, counters, guia_30s, resumo_defensivo  # noqa: E402
from pokedex import Pokedex  # noqa: E402
from seguranca import SegurancaMiddleware  # noqa: E402

BASE = Path(__file__).parent
FRONT = BASE.parent / "frontend"
dex = Pokedex()
app = FastAPI(title="PokeGG", docs_url="/api/docs")
app.add_middleware(SegurancaMiddleware)


def _sprite_local(poke):
    # Arte servida pelo próprio backend (cache em /api/sprite): não depende
    # de raw.githubusercontent.com no navegador do visitante.
    return f"/api/sprite/{poke['id']}.png" if poke and poke.get("sprite") else None


def _com_pt(poke):
    return {**poke, "sprite": _sprite_local(poke),
            "tipos_pt": [TIPOS_PT[t] for t in poke["tipos"]]}


# ---------- meta / pokédex (público, sem login) ----------

@app.get("/api/meta")
def meta():
    dados = json.loads((BASE / "meta.json").read_text(encoding="utf-8"))
    entradas = []
    for entrada in dados["entradas"]:
        poke = dex.um(entrada["nome"])
        entradas.append({**entrada,
                         "tipos_pt": [TIPOS_PT[t] for t in poke["tipos"]] if poke else [],
                         "sprite": _sprite_local(poke),
                         "sem_leitura": entrada["uso_pct"] is None})
    entradas.sort(key=lambda e: -(e["uso_pct"] or -1))
    return {**dados, "entradas": entradas}


@app.get("/api/pokemon")
def listar(q: str = Query("", max_length=40)):
    return {"total": len(dex.buscar(q)),
            "pokemon": [_com_pt(p) for p in dex.buscar(q)]}


@app.get("/api/pokemon/{nome}")
def detalhe(nome: str):
    if len(nome) > 40:
        raise HTTPException(404, "Pokémon não encontrado")
    poke = dex.um(nome)
    if not poke:
        raise HTTPException(404, "Pokémon não encontrado")
    chart = dex.chart()
    return {**_com_pt(poke), "defesa": resumo_defensivo(poke["tipos"], chart),
            "guia_30s": guia_30s(poke, chart)}


@app.get("/api/counter/{nome}")
def counter(nome: str):
    if len(nome) > 40:
        raise HTTPException(404, "Pokémon não encontrado")
    alvo = dex.um(nome)
    if not alvo:
        raise HTTPException(404, "Pokémon não encontrado")
    resultado = counters(alvo, dex.todos(), dex.chart())
    for c in resultado:
        c["sprite"] = _sprite_local(c) if c.get("id") else None
    return {"alvo": _com_pt(alvo),
            "counters": resultado,
            "nota": "Leitura por tipo, velocidade e ataque base. Não é dado de batalha do jogo."}


class TimeIn(BaseModel):
    nomes: list[str] = Field(min_length=1, max_length=6)


def _resolver_time(nomes):
    time = []
    for nome in nomes:
        if len(nome) > 40:
            raise HTTPException(422, "Nome de Pokémon inválido")
        poke = dex.um(nome)
        if not poke:
            raise HTTPException(404, f"Pokémon não encontrado: {nome}")
        time.append(poke)
    return time


@app.post("/api/time")
def time_analise(corpo: TimeIn):
    time = _resolver_time(corpo.nomes)
    return {"time": [_com_pt(p) for p in time],
            "analise": analisar_time(time, dex.chart())}


@app.get("/api/sprite/{poke_id}.png")
def sprite(poke_id: int):
    """Arte oficial via backend com cache em disco (fetch uma vez por id)."""
    if not 1 <= poke_id <= 10000:
        raise HTTPException(404, "Sprite não encontrado")
    from pokedex import CACHE_DIR
    destino = CACHE_DIR / "sprites" / f"{poke_id}.png"
    if not destino.exists():
        import os as _os
        import ssl as _ssl

        import httpx
        url = ("https://raw.githubusercontent.com/PokeAPI/sprites/master/"
               f"sprites/pokemon/other/official-artwork/{poke_id}.png")
        proxy = _os.environ.get("https_proxy") or _os.environ.get("HTTPS_PROXY")
        bundle = "/etc/ssl/certs/ca-certificates.crt"
        verify = (_ssl.create_default_context(cafile=bundle)
                  if _os.path.exists(bundle) else True)
        try:
            with httpx.Client(timeout=20, trust_env=False, proxy=proxy,
                              verify=verify, follow_redirects=True) as cliente:
                resp = cliente.get(url)
                resp.raise_for_status()
        except Exception:
            raise HTTPException(404, "Sprite não encontrado")
        if not resp.content.startswith(b"\x89PNG"):
            raise HTTPException(404, "Sprite não encontrado")
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_bytes(resp.content)
    return FileResponse(destino, media_type="image/png",
                        headers={"Cache-Control": "public, max-age=604800"})


@app.get("/api/saude")
def saude():
    return {"ok": True, "roster": len(dex.todos()), "tipos": len(dex.chart())}


# ---------- login / conta ----------

class CredenciaisIn(BaseModel):
    email: str = Field(max_length=254)
    senha: str = Field(min_length=8, max_length=128)


def _por_cookie(resposta, token):
    resposta.set_cookie(
        auth.COOKIE, token, max_age=auth.SESSAO_SEGUNDOS, path="/",
        httponly=True, samesite="lax",
        secure=os.environ.get("POKEGG_COOKIE_SECURE") == "1")


def _usuario_logado(pokegg_sessao):
    usuario = auth.usuario_da_sessao(pokegg_sessao)
    if not usuario:
        raise HTTPException(401, "Faça login para continuar")
    return usuario


@app.post("/api/auth/cadastro", status_code=201)
def cadastro(corpo: CredenciaisIn, resposta: Response):
    email = auth.normalizar_email(corpo.email)
    if not auth.email_valido(email):
        raise HTTPException(422, "E-mail inválido")
    usuario_id = auth.cadastrar(email, corpo.senha)
    if usuario_id is None:
        # Genérico de propósito: não confirma se o e-mail já tem conta.
        raise HTTPException(409, "Não foi possível cadastrar com esses dados. "
                                 "Se já tiver conta, faça login.")
    _por_cookie(resposta, auth.criar_sessao(usuario_id))
    return {"email": email}


@app.post("/api/auth/login")
def login(corpo: CredenciaisIn, resposta: Response):
    email = auth.normalizar_email(corpo.email)
    usuario_id = auth.autenticar(email, corpo.senha) if auth.email_valido(email) else None
    if usuario_id is None:
        raise HTTPException(401, "E-mail ou senha incorretos.")
    _por_cookie(resposta, auth.criar_sessao(usuario_id))
    return {"email": email}


@app.post("/api/auth/logout")
def logout(resposta: Response, pokegg_sessao: str | None = Cookie(default=None)):
    auth.encerrar_sessao(pokegg_sessao)
    resposta.delete_cookie(auth.COOKIE, path="/", httponly=True, samesite="lax")
    return {"ok": True}


@app.get("/api/auth/eu")
def eu(pokegg_sessao: str | None = Cookie(default=None)):
    usuario = _usuario_logado(pokegg_sessao)
    return {"email": usuario["email"]}


class ExcluirContaIn(BaseModel):
    senha: str = Field(min_length=1, max_length=128)


@app.delete("/api/auth/conta")
def excluir_conta(corpo: ExcluirContaIn, resposta: Response,
                  pokegg_sessao: str | None = Cookie(default=None)):
    usuario = _usuario_logado(pokegg_sessao)
    if auth.autenticar(usuario["email"], corpo.senha) != usuario["id"]:
        raise HTTPException(401, "Senha incorreta.")
    auth.excluir_conta(usuario["id"])  # apaga sessões e times junto (cascade)
    resposta.delete_cookie(auth.COOKIE, path="/", httponly=True, samesite="lax")
    return {"ok": True}


# ---------- times salvos (por usuário) ----------

class SalvarTimeIn(BaseModel):
    nome: str = Field(min_length=1, max_length=60)
    nomes: list[str] = Field(min_length=1, max_length=6)


@app.get("/api/times")
def listar_times(pokegg_sessao: str | None = Cookie(default=None)):
    usuario = _usuario_logado(pokegg_sessao)
    return {"times": auth.listar_times(usuario["id"])}


@app.post("/api/times", status_code=201)
def salvar_time(corpo: SalvarTimeIn,
                pokegg_sessao: str | None = Cookie(default=None)):
    usuario = _usuario_logado(pokegg_sessao)
    nome = corpo.nome.strip()
    if not nome:
        raise HTTPException(422, "Dá um nome pro time")
    nomes = [n.strip().lower() for n in corpo.nomes]
    if len(set(nomes)) != len(nomes):
        raise HTTPException(422, "Time não pode repetir Pokémon")
    _resolver_time(nomes)  # valida que todos existem
    salvo = auth.salvar_time(usuario["id"], nome, nomes)
    if salvo is None:
        raise HTTPException(409, f"Limite de {auth.MAX_TIMES_POR_USUARIO} times salvos")
    return salvo


@app.get("/api/times/{time_id}")
def obter_time(time_id: int, pokegg_sessao: str | None = Cookie(default=None)):
    usuario = _usuario_logado(pokegg_sessao)
    time = auth.obter_time(usuario["id"], time_id)
    if not time:  # de outro usuário também é 404: não vaza existência
        raise HTTPException(404, "Time não encontrado")
    return time


@app.delete("/api/times/{time_id}")
def excluir_time(time_id: int, pokegg_sessao: str | None = Cookie(default=None)):
    usuario = _usuario_logado(pokegg_sessao)
    if not auth.excluir_time(usuario["id"], time_id):
        raise HTTPException(404, "Time não encontrado")
    return {"ok": True}


@app.get("/")
def home():
    return FileResponse(FRONT / "index.html")


app.mount("/", StaticFiles(directory=FRONT, html=True), name="front")
