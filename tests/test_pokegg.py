"""Testes do PokeGG: lógica pura + endpoints com PokéAPI mockada (seed real)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "backend"))

from fastapi.testclient import TestClient  # noqa: E402

import main  # noqa: E402
from logic import analisar_time, counters, fraquezas, multiplicador, papel  # noqa: E402
from pokedex import Pokedex, resumir_pokemon, resumir_tipo  # noqa: E402

dex = Pokedex()
CHART = dex.chart()
TODOS = dex.todos()
POR_NOME = {p["nome"]: p for p in TODOS}


def test_seed_tem_roster_e_tipos():
    assert len(TODOS) == 90
    assert len(CHART) == 18
    assert POR_NOME["rillaboom"]["tipos"] == ["grass"]
    assert POR_NOME["heatran"]["tipos"] == ["fire", "steel"]


def test_multiplicador_conhecido():
    assert multiplicador("fire", ["grass"], CHART) == 2
    assert multiplicador("electric", ["ground"], CHART) == 0
    assert multiplicador("ice", ["grass", "dragon"], CHART) == 4
    assert multiplicador("grass", ["fire", "steel"], CHART) == 0.25


def test_fraquezas_heatran():
    f = fraquezas(["fire", "steel"], CHART)
    assert f["ground"] == 4
    assert f["poison"] == 0
    assert f["grass"] == 0.25


def test_counter_rillaboom_bate_super_efetivo():
    resultado = counters(POR_NOME["rillaboom"], TODOS, CHART)
    assert resultado and resultado[0]["mult_ataque"] == 2
    assert all(c["nome"] != "rillaboom" for c in resultado)
    assert all(c["porque"] for c in resultado)


def test_time_detecta_buraco():
    time = [POR_NOME[n] for n in ("rillaboom", "venusaur", "leafeon")]
    analise = analisar_time(time, CHART)
    assert analise["buracos"]["fire"]["quantos"] == 3
    assert any("Fogo" in a for a in analise["alertas"])
    assert analise["tamanho"] == 3


def test_papel_derivado_de_stats():
    rapido = {"hp": 70, "attack": 120, "defense": 60, "special-attack": 60,
              "special-defense": 60, "speed": 130}
    assert "rápido" in papel(rapido)


class ClienteFake:
    """Mock da PokéAPI: só responde o que o teste mandar."""
    def __init__(self, respostas):
        self.respostas = respostas
        self.chamadas = []

    def get(self, url):
        self.chamadas.append(url)
        dados = self.respostas[url.rsplit("/", 1)[-1]]

        class Resp:
            def raise_for_status(self):
                pass

            def json(self):
                return dados
        return Resp()


def test_resumir_e_buscar_fora_do_roster_com_mock(tmp_path, monkeypatch):
    monkeypatch.setenv("POKEGG_CACHE_DIR", str(tmp_path))
    import pokedex
    monkeypatch.setattr(pokedex, "CACHE_DIR", tmp_path)
    bruto = {"id": 25, "name": "pikachu", "height": 4, "weight": 60,
             "types": [{"slot": 1, "type": {"name": "electric"}}],
             "stats": [{"base_stat": 35, "stat": {"name": "hp"}},
                       {"base_stat": 55, "stat": {"name": "attack"}},
                       {"base_stat": 40, "stat": {"name": "defense"}},
                       {"base_stat": 50, "stat": {"name": "special-attack"}},
                       {"base_stat": 50, "stat": {"name": "special-defense"}},
                       {"base_stat": 90, "stat": {"name": "speed"}}],
             "abilities": [{"is_hidden": False, "ability": {"name": "static"}}],
             "sprites": {"front_default": "x.png", "other": {}}}
    assert resumir_pokemon(bruto)["tipos"] == ["electric"]
    tipo = resumir_tipo({"damage_relations": {
        "double_damage_to": [{"name": "water"}], "half_damage_to": [],
        "no_damage_to": [{"name": "ground"}]}})
    assert tipo == {"dobro": ["water"], "metade": [], "sem_efeito": ["ground"]}
    fake = ClienteFake({"missingno-test": bruto})
    dex_fake = Pokedex(cliente=fake)
    poke = dex_fake.um("missingno-test")
    assert poke["nome"] == "pikachu" and len(fake.chamadas) == 1
    # Segunda vez vem do cache, sem nova chamada.
    assert dex_fake.um("missingno-test")["nome"] == "pikachu"
    assert len(fake.chamadas) == 1


cliente = TestClient(main.app)


def test_endpoint_meta_rotulado():
    dados = cliente.get("/api/meta").json()
    assert dados["regulation"] == "M-D"
    rillaboom = next(e for e in dados["entradas"] if e["nome"] == "rillaboom")
    assert rillaboom["uso_pct"] == 49.3 and rillaboom["leitura"]
    sem = [e for e in dados["entradas"] if e["sem_leitura"]]
    assert sem and all(e["uso_pct"] is None for e in sem)


def test_endpoint_pokemon_e_busca():
    p = cliente.get("/api/pokemon/heatran").json()
    assert p["tipos_pt"] == ["Fogo", "Aço"]
    assert any(f["tipo"] == "ground" and f["mult"] == 4 for f in p["defesa"]["fraco_a"])
    assert p["guia_30s"]["velocidade_base"] == 77
    busca = cliente.get("/api/pokemon", params={"q": "rilla"}).json()
    assert [x["nome"] for x in busca["pokemon"]] == ["rillaboom"]
    assert cliente.get("/api/pokemon/nao-existe-xyz").status_code == 404


def test_endpoint_counter_e_time():
    dados = cliente.get("/api/counter/rillaboom").json()
    assert dados["alvo"]["nome"] == "rillaboom" and dados["counters"]
    resp = cliente.post("/api/time", json={"nomes": ["rillaboom", "heatran", "incineroar"]})
    assert resp.status_code == 200
    assert resp.json()["analise"]["tamanho"] == 3
    assert cliente.post("/api/time", json={"nomes": []}).status_code == 422
    assert cliente.post("/api/time", json={"nomes": ["x"] * 7}).status_code == 422


def test_paginas_servidas():
    for caminho in ("/", "/pokemon.html", "/counter.html", "/time.html"):
        resp = cliente.get(caminho)
        assert resp.status_code == 200 and "Poke" in resp.text
    assert "sem afiliação" in cliente.get("/").text
