"""Dados da PokéAPI com cache em disco (TTL) e seed versionado.

Ordem de leitura: seed do repo (roster completo) sobreposto pelo cache
fresco -> rede só para entrada do roster que faltar, gravando cache.
Nome fora do roster da Regulation nunca vai à rede: retorna None (404),
sem gastar PokéAPI nem aceitar Pokémon ilegal no time/counter.
"""
import json
import logging
import os
import re
import ssl
import threading
import time
import unicodedata
from pathlib import Path

import httpx

BASE = Path(__file__).parent
SEED_DIR = BASE / "data_seed"
CACHE_DIR = Path(os.environ.get("POKEGG_CACHE_DIR", BASE / "data_cache"))
API = "https://pokeapi.co/api/v2"
log = logging.getLogger("pokegg.pokedex")

try:
    from logic import TODOS_TIPOS
except ImportError:  # import como backend.pokedex
    from .logic import TODOS_TIPOS  # type: ignore

_TIPOS = set(TODOS_TIPOS)
_STATS = {"hp", "attack", "defense", "special-attack", "special-defense", "speed"}
# Nome "de espécie" que o jogador digita -> forma padrão que está no roster.
ALIASES = {
    "aegislash": "aegislash-shield", "basculegion": "basculegion-male",
    "gourgeist": "gourgeist-average", "indeedee": "indeedee-male",
    "lycanroc": "lycanroc-midday", "maushold": "maushold-family-of-four",
    "meowstic": "meowstic-male", "mimikyu": "mimikyu-disguised",
    "morpeko": "morpeko-full-belly", "palafin": "palafin-zero",
    "squawkabilly": "squawkabilly-green-plumage",
    "tatsugiri": "tatsugiri-curly", "toxtricity": "toxtricity-amped",
    "pyroar": "pyroar-male",
}
# Nome do roster -> nome na PokéAPI, quando diferem (hoje nenhum; o
# mecanismo fica para a próxima forma que a PokéAPI nomear diferente).
NOME_NA_POKEAPI = {}


def _ttl():
    try:
        return max(0, int(os.environ.get("POKEGG_CACHE_TTL", 7 * 24 * 3600)))
    except ValueError:
        log.warning("POKEGG_CACHE_TTL inválido; usando 7 dias")
        return 7 * 24 * 3600


TTL_SEGUNDOS = _ttl()


def normalizar_nome(nome):
    """'Mr. Mime'/'Farfetch'd'/'Rotom Wash' -> slug da PokéAPI."""
    texto = unicodedata.normalize("NFKD", str(nome or ""))
    texto = "".join(c for c in texto if not unicodedata.combining(c))
    texto = texto.strip().lower().replace("'", "").replace(".", "")
    texto = re.sub(r"[\s_]+", "-", texto)
    texto = re.sub(r"-+", "-", texto).strip("-")
    return ALIASES.get(texto, texto)


def _ler_json(caminho):
    try:
        return json.loads(Path(caminho).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _gravar_cache(nome, dados):
    """Escrita atômica e tolerante a disco somente-leitura (cache é bônus)."""
    try:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        destino = CACHE_DIR / f"{nome}.json"
        tmp = CACHE_DIR / f".{nome}.{os.getpid()}.{threading.get_ident()}.tmp"
        tmp.write_text(json.dumps({"gravado_em": time.time(), "dados": dados},
                                  ensure_ascii=False), encoding="utf-8")
        tmp.replace(destino)
    except OSError:
        log.warning("não consegui gravar cache %s", nome, exc_info=True)


def _cache_fresco(nome):
    bruto = _ler_json(CACHE_DIR / f"{nome}.json")
    if not isinstance(bruto, dict) or "dados" not in bruto:
        return None
    gravado = bruto.get("gravado_em")
    if not isinstance(gravado, (int, float)):
        return None
    if time.time() - gravado < TTL_SEGUNDOS:
        return bruto["dados"]
    return None


_SLUG_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
_CAMPOS_POKE = {"id", "nome", "tipos", "stats", "total_stats",
                "habilidades", "sprite", "altura_m", "peso_kg"}


def _numero(valor, minimo, maximo):
    return (isinstance(valor, (int, float))
            and not isinstance(valor, bool)
            and minimo <= valor <= maximo)


def poke_valido(poke):
    """Validação COMPLETA da entrada (seed/cache/rede): todos os
    campos que lógica e front consomem, com tipo e faixa plausível.
    Entrada envenenada/corrompida é descartada inteira, nunca quebra
    counter/time nem vaza campo arbitrário para a página."""
    if not isinstance(poke, dict) or set(poke) != _CAMPOS_POKE:
        return False
    if not isinstance(poke["id"], int) or isinstance(poke["id"], bool) \
            or not 1 <= poke["id"] <= 20000:
        return False
    if not isinstance(poke["nome"], str) or len(poke["nome"]) > 40 \
            or not _SLUG_RE.match(poke["nome"]):
        return False
    tipos = poke["tipos"]
    if not isinstance(tipos, list) or not 1 <= len(tipos) <= 2 \
            or len(set(tipos)) != len(tipos) \
            or not all(t in _TIPOS for t in tipos):
        return False
    stats = poke["stats"]
    if not isinstance(stats, dict) or set(stats) != _STATS \
            or not all(isinstance(v, int) and not isinstance(v, bool)
                       and 1 <= v <= 255 for v in stats.values()):
        return False
    if poke["total_stats"] != sum(stats.values()):
        return False
    habilidades = poke["habilidades"]
    if not isinstance(habilidades, list) or len(habilidades) > 4:
        return False
    for habilidade in habilidades:
        if not isinstance(habilidade, dict) \
                or set(habilidade) != {"nome", "oculta"} \
                or not isinstance(habilidade["nome"], str) \
                or not _SLUG_RE.match(habilidade["nome"]) \
                or not isinstance(habilidade["oculta"], bool):
            return False
    sprite = poke["sprite"]
    if sprite is not None and not (
            isinstance(sprite, str) and len(sprite) <= 300
            and _host_permitido(sprite, {"raw.githubusercontent.com"})):
        return False
    return (_numero(poke["altura_m"], 0.1, 100)
            and _numero(poke["peso_kg"], 0.1, 10000))


def resumir_pokemon(bruto):
    stats = {s["stat"]["name"]: s["base_stat"] for s in bruto["stats"]}
    sprites = bruto.get("sprites") or {}
    oficial = ((sprites.get("other") or {}).get("official-artwork") or {}).get("front_default")
    return {
        "id": bruto["id"], "nome": bruto["name"],
        "tipos": [t["type"]["name"] for t in sorted(bruto["types"], key=lambda x: x["slot"])],
        "stats": stats, "total_stats": sum(stats.values()),
        "habilidades": [{"nome": a["ability"]["name"], "oculta": a["is_hidden"]}
                        for a in bruto["abilities"]],
        "sprite": oficial or sprites.get("front_default"),
        "altura_m": bruto["height"] / 10, "peso_kg": bruto["weight"] / 10,
    }


def resumir_tipo(bruto):
    rel = bruto["damage_relations"]
    return {
        "dobro": [t["name"] for t in rel["double_damage_to"]],
        "metade": [t["name"] for t in rel["half_damage_to"]],
        "sem_efeito": [t["name"] for t in rel["no_damage_to"]],
    }


def _chart_valido(chart):
    """Chart completo: os 18 tipos, listas só de tipos válidos, sem
    duplicata e sem contradição (um tipo não pode ser dobro E metade
    contra o mesmo defensor)."""
    if not isinstance(chart, dict) or set(chart) != _TIPOS:
        return False
    for relacao in chart.values():
        if not isinstance(relacao, dict) \
                or set(relacao) != {"dobro", "metade", "sem_efeito"}:
            return False
        vistos = []
        for chave in ("dobro", "metade", "sem_efeito"):
            lista = relacao[chave]
            if not isinstance(lista, list) \
                    or not all(t in _TIPOS for t in lista) \
                    or len(set(lista)) != len(lista):
                return False
            vistos += lista
        if len(set(vistos)) != len(vistos):
            return False
    return True


_cliente_http = None
_cliente_lock = threading.Lock()


def cliente_http():
    """Cliente httpx compartilhado (thread-safe), proxy explícito se houver.

    trust_env=False: alguns ambientes têm no_proxy que o httpx não parseia;
    o proxy, quando existe, vai explícito.
    """
    global _cliente_http
    with _cliente_lock:
        if _cliente_http is None:
            proxy = os.environ.get("https_proxy") or os.environ.get("HTTPS_PROXY")
            bundle = "/etc/ssl/certs/ca-certificates.crt"
            verify = (ssl.create_default_context(cafile=bundle)
                      if os.path.exists(bundle) else True)
            _cliente_http = httpx.Client(
                timeout=8, trust_env=False, proxy=proxy, verify=verify,
                # Redirect NÃO é seguido automaticamente: quem chama
                # confere o destino contra uma whitelist de hosts
                # (senão um upstream comprometido redireciona o
                # servidor para rede interna — SSRF).
                follow_redirects=False,
                headers={"User-Agent": "PokeGG/1.0 (fan app; cache local)"})
        return _cliente_http


def _host_permitido(url, hosts):
    from urllib.parse import urlparse
    partes = urlparse(url)
    return partes.scheme == "https" and partes.hostname in hosts


def baixar_bytes(url, max_bytes=2 * 1024 * 1024, hosts=()):
    """GET binário com teto de tamanho e whitelist de hosts (inclusive
    em redirect, no máx. 3 saltos); None em qualquer falha."""
    try:
        for _ in range(4):
            if hosts and not _host_permitido(url, hosts):
                return None
            with cliente_http().stream("GET", url) as resp:
                if resp.status_code in (301, 302, 303, 307, 308):
                    destino = resp.headers.get("location", "")
                    from urllib.parse import urljoin
                    url = urljoin(url, destino)
                    continue
                resp.raise_for_status()
                partes, total = [], 0
                for pedaco in resp.iter_bytes():
                    total += len(pedaco)
                    if total > max_bytes:
                        return None
                    partes.append(pedaco)
                return b"".join(partes)
        return None
    except Exception:
        return None


class Pokedex:
    def __init__(self, cliente=None):
        self.cliente = cliente  # injetável para testes (mock)
        self._pokemon = None
        self._chart = None
        self._roster_cache = None  # (mtime, lista)
        self._falhas = {}  # nome -> instante da última falha de rede
        self._base_cache = None  # (mtimes, por_nome)
        self._lock = threading.Lock()

    def _buscar(self, caminho):
        if self.cliente is not None:
            resp = self.cliente.get(f"{API}{caminho}")
            resp.raise_for_status()
            return resp.json()
        # Rede real: host fixo pokeapi.co, sem redirect p/ fora e com
        # teto de corpo (resposta gigante não estoura a memória).
        bruto = baixar_bytes(f"{API}{caminho}", max_bytes=2 * 1024 * 1024,
                             hosts={"pokeapi.co"})
        if bruto is None:
            raise RuntimeError("PokéAPI indisponível ou resposta inválida")
        return json.loads(bruto.decode("utf-8"))

    def roster(self):
        caminho = BASE / "roster.json"
        try:
            mtime = caminho.stat().st_mtime
        except OSError:
            return []
        if self._roster_cache and self._roster_cache[0] == mtime:
            return list(self._roster_cache[1])
        dados = _ler_json(caminho) or {}
        lista = [n for n in dados.get("pokemon", []) if isinstance(n, str)]
        lista = list(dict.fromkeys(lista))  # sem duplicatas, ordem do arquivo
        self._roster_cache = (mtime, lista)
        return list(lista)

    def chart(self):
        if self._chart is None:
            with self._lock:
                if self._chart is None:
                    chart = _cache_fresco("tipos")
                    if not _chart_valido(chart):
                        chart = _ler_json(SEED_DIR / "tipos.json")
                    if not _chart_valido(chart):
                        chart = {t: resumir_tipo(self._buscar(f"/type/{t}"))
                                 for t in TODOS_TIPOS}
                        _gravar_cache("tipos", chart)
                    self._chart = chart
        return self._chart

    def _base_sem_rede(self):
        """Seed + cache fresco, só entradas válidas do roster (cache velho
        de um roster antigo nunca esconde o seed novo nem vaza ilegal).
        Cacheado por mtime: sprite/saúde não reparseiam o seed a cada hit."""
        def mtime(caminho):
            try:
                return caminho.stat().st_mtime
            except OSError:
                return None
        chave = (mtime(SEED_DIR / "pokemon.json"),
                 mtime(CACHE_DIR / "pokemon.json"),
                 mtime(BASE / "roster.json"))
        if self._base_cache and self._base_cache[0] == chave:
            return self._base_cache[1]
        roster = set(self.roster())
        por_nome = {}
        for fonte in (_ler_json(SEED_DIR / "pokemon.json"),
                      _cache_fresco("pokemon")):
            if isinstance(fonte, list):
                for poke in fonte:
                    if poke_valido(poke) and poke["nome"] in roster:
                        por_nome[poke["nome"]] = poke
        self._base_cache = (chave, por_nome)
        return por_nome

    def todos(self):
        if self._pokemon is None:
            with self._lock:
                if self._pokemon is None:
                    roster = self.roster()
                    por_nome = self._base_sem_rede()
                    faltam = [n for n in roster if n not in por_nome]
                    for nome in faltam:
                        poke = self._da_rede(nome)
                        if poke:
                            por_nome[nome] = poke
                    if faltam and len(por_nome) == len(roster):
                        _gravar_cache("pokemon", [por_nome[n] for n in roster])
                    elif faltam:
                        log.error("roster incompleto: %d/%d carregados",
                                  len(por_nome), len(roster))
                    self._pokemon = [por_nome[n] for n in roster
                                     if n in por_nome]
        return self._pokemon

    def _da_rede(self, nome):
        """Um Pokémon do roster via cache individual/rede, com pausa de 60s
        após falha para não martelar a PokéAPI a cada visita."""
        cacheado = _cache_fresco(f"poke-{nome}")
        if poke_valido(cacheado) and cacheado["nome"] == nome:
            return cacheado
        if time.time() - self._falhas.get(nome, 0) < 60:
            return None
        try:
            poke = resumir_pokemon(
                self._buscar(f"/pokemon/{NOME_NA_POKEAPI.get(nome, nome)}"))
        except Exception:
            self._falhas[nome] = time.time()
            log.warning("PokéAPI falhou para %s", nome, exc_info=True)
            return None
        if poke.get("nome") == NOME_NA_POKEAPI.get(nome):
            poke["nome"] = nome
        if not poke_valido(poke) or poke["nome"] != nome:
            self._falhas[nome] = time.time()
            return None
        _gravar_cache(f"poke-{nome}", poke)
        return poke

    def um(self, nome):
        nome = normalizar_nome(nome)
        if not nome or nome not in set(self.roster()):
            return None  # fora da Regulation: 404 sem tocar na rede
        for poke in self.todos():
            if poke["nome"] == nome:
                return poke
        return self._da_rede(nome)

    def buscar(self, termo):
        termo = normalizar_nome(termo)
        lista = self.todos()
        if not termo:
            return lista
        sem_hifen = termo.replace("-", "")
        return [p for p in lista
                if termo in p["nome"] or sem_hifen in p["nome"].replace("-", "")]

    def ids_roster(self):
        return {p["id"] for p in self._base_sem_rede().values()}

    def status(self):
        """Saúde sem rede: quantos do roster o seed/cache já cobre."""
        carregados = len(self._base_sem_rede())
        total = len(self.roster())
        chart = _cache_fresco("tipos") or _ler_json(SEED_DIR / "tipos.json")
        return {"ok": carregados == total and _chart_valido(chart),
                "roster": carregados, "roster_total": total,
                "tipos": len(chart) if isinstance(chart, dict) else 0}


# ---------- sprites (arte parada + GIF animado), cache em disco ----------

_SPRITES = "https://raw.githubusercontent.com/PokeAPI/sprites/master/sprites/pokemon"
_NEGATIVO_TTL = 24 * 3600
_SPRITE_MAX_BYTES = 2 * 1024 * 1024  # maior arte real: ~215 KB
_travas_sprite = {}
_travas_sprite_lock = threading.Lock()


def _trava_sprite(chave):
    with _travas_sprite_lock:
        return _travas_sprite.setdefault(chave, threading.Lock())


def sprite_bytes(poke_id, animado=False):
    """(bytes, media_type) do sprite, ou None. Só ids do roster (quem chama
    confere); busca uma vez e cacheia, inclusive o 'não existe' por 1 dia.
    Download serializado por id: rajada no mesmo sprite não vira rajada
    no upstream nem escrita concorrente no mesmo arquivo."""
    pasta = CACHE_DIR / ("sprites-animados" if animado else "sprites")
    ext = "gif" if animado else "png"
    destino = pasta / f"{poke_id}.{ext}"
    media = "image/gif" if animado else "image/png"
    magia = b"GIF8" if animado else b"\x89PNG"

    def do_cache():
        try:
            if destino.exists() and destino.stat().st_size <= _SPRITE_MAX_BYTES:
                dados = destino.read_bytes()
                if dados.startswith(magia):
                    return dados, media
        except OSError:
            pass
        return None

    cacheado = do_cache()
    if cacheado:
        return cacheado
    with _trava_sprite((poke_id, animado)):
        cacheado = do_cache()  # outra thread pode ter baixado enquanto esperava
        if cacheado:
            return cacheado
        marcador = pasta / f"{poke_id}.404"
        try:
            if marcador.exists() and time.time() - marcador.stat().st_mtime < _NEGATIVO_TTL:
                return None
        except OSError:
            pass
        if animado:
            urls = [f"{_SPRITES}/other/showdown/{poke_id}.gif",
                    f"{_SPRITES}/versions/generation-v/black-white/animated/{poke_id}.gif"]
        else:
            urls = [f"{_SPRITES}/other/official-artwork/{poke_id}.png",
                    f"{_SPRITES}/{poke_id}.png"]
        dados = None
        for url in urls:
            bruto = baixar_bytes(url, max_bytes=_SPRITE_MAX_BYTES,
                                 hosts={"raw.githubusercontent.com"})
            if bruto and bruto.startswith(magia):
                dados = bruto
                break
        try:
            pasta.mkdir(parents=True, exist_ok=True)
            if dados:
                tmp = pasta / f".{poke_id}.{os.getpid()}.{threading.get_ident()}.tmp"
                tmp.write_bytes(dados)
                tmp.replace(destino)
            else:
                marcador.write_bytes(b"")
        except OSError:
            log.warning("não consegui cachear sprite %s", poke_id, exc_info=True)
        return (dados, media) if dados else None
