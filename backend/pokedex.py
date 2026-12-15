"""Dados da PokéAPI com cache em disco (TTL) e seed versionado.

Ordem de leitura: cache fresco -> seed do repo -> rede (e grava cache).
Nunca bate na PokéAPI a cada visita: seed cobre o roster; rede só para
nome fora do roster ou seed ausente, sempre gravando cache.
"""
import json
import os
import ssl
import time
from pathlib import Path

import httpx

BASE = Path(__file__).parent
SEED_DIR = BASE / "data_seed"
CACHE_DIR = Path(os.environ.get("POKEGG_CACHE_DIR", BASE / "data_cache"))
TTL_SEGUNDOS = int(os.environ.get("POKEGG_CACHE_TTL", 7 * 24 * 3600))
API = "https://pokeapi.co/api/v2"


def _ler_json(caminho):
    try:
        return json.loads(Path(caminho).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _gravar_cache(nome, dados):
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    (CACHE_DIR / f"{nome}.json").write_text(
        json.dumps({"gravado_em": time.time(), "dados": dados}, ensure_ascii=False),
        encoding="utf-8")


def _cache_fresco(nome):
    bruto = _ler_json(CACHE_DIR / f"{nome}.json")
    if bruto and time.time() - bruto.get("gravado_em", 0) < TTL_SEGUNDOS:
        return bruto["dados"]
    return None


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


class Pokedex:
    def __init__(self, cliente=None):
        self.cliente = cliente  # injetável para testes (mock)
        self._pokemon = None
        self._chart = None

    def _buscar(self, caminho):
        if self.cliente is not None:
            resp = self.cliente.get(f"{API}{caminho}")
        else:
            # trust_env=False: alguns ambientes têm no_proxy que o httpx não
            # parseia; o proxy, quando existe, vai explícito.
            proxy = os.environ.get("https_proxy") or os.environ.get("HTTPS_PROXY")
            bundle = "/etc/ssl/certs/ca-certificates.crt"
            verify = (ssl.create_default_context(cafile=bundle)
                      if os.path.exists(bundle) else True)
            with httpx.Client(timeout=20, trust_env=False, proxy=proxy,
                              verify=verify) as cliente:
                resp = cliente.get(f"{API}{caminho}")
        resp.raise_for_status()
        return resp.json()

    def roster(self):
        dados = _ler_json(BASE / "roster.json") or {}
        return dados.get("pokemon", [])

    def chart(self):
        if self._chart is None:
            self._chart = (_cache_fresco("tipos")
                           or _ler_json(SEED_DIR / "tipos.json"))
            if self._chart is None:
                from logic import TODOS_TIPOS
                self._chart = {t: resumir_tipo(self._buscar(f"/type/{t}"))
                               for t in TODOS_TIPOS}
                _gravar_cache("tipos", self._chart)
        return self._chart

    def todos(self):
        if self._pokemon is None:
            dados = _cache_fresco("pokemon") or _ler_json(SEED_DIR / "pokemon.json")
            if dados is None:
                dados = [resumir_pokemon(self._buscar(f"/pokemon/{nome}"))
                         for nome in self.roster()]
                _gravar_cache("pokemon", dados)
            self._pokemon = dados
        return self._pokemon

    def um(self, nome):
        nome = nome.strip().lower().replace(" ", "-")
        for poke in self.todos():
            if poke["nome"] == nome:
                return poke
        # Fora do roster: cache individual, depois rede uma vez.
        cacheado = _cache_fresco(f"poke-{nome}")
        if cacheado:
            return cacheado
        try:
            poke = resumir_pokemon(self._buscar(f"/pokemon/{nome}"))
        except Exception:
            return None
        _gravar_cache(f"poke-{nome}", poke)
        return poke

    def buscar(self, termo):
        termo = (termo or "").strip().lower()
        lista = self.todos()
        if not termo:
            return lista
        return [p for p in lista if termo in p["nome"]]
