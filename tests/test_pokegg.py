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
    roster = dex.roster()
    assert len(roster) == 288 and len(set(roster)) == 288
    # Seed cobre o roster inteiro, na ordem, sem ilegal de outra Regulation.
    assert [p["nome"] for p in TODOS] == roster
    assert len({p["id"] for p in TODOS}) == 288
    assert len(CHART) == 18
    assert POR_NOME["rillaboom"]["tipos"] == ["grass"]
    assert POR_NOME["heatran"]["tipos"] == ["fire", "steel"]
    assert POR_NOME["pyroar-male"]["id"] == 668
    for ilegal in ("amoonguss", "flutter-mane", "chien-pao", "mewtwo"):
        assert ilegal not in POR_NOME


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


def test_resumir_e_buscar_com_mock(tmp_path, monkeypatch):
    import pokedex
    monkeypatch.setattr(pokedex, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(pokedex, "SEED_DIR", tmp_path)  # seed vazio
    bruto = {"id": 25, "name": "pikachu", "height": 4, "weight": 60,
             "types": [{"slot": 1, "type": {"name": "electric"}}],
             "stats": [{"base_stat": 35, "stat": {"name": "hp"}},
                       {"base_stat": 55, "stat": {"name": "attack"}},
                       {"base_stat": 40, "stat": {"name": "defense"}},
                       {"base_stat": 50, "stat": {"name": "special-attack"}},
                       {"base_stat": 50, "stat": {"name": "special-defense"}},
                       {"base_stat": 90, "stat": {"name": "speed"}}],
             "abilities": [{"is_hidden": False, "ability": {"name": "static"}}],
             "sprites": {"front_default":
                         "https://raw.githubusercontent.com/PokeAPI/sprites/"
                         "master/sprites/pokemon/25.png", "other": {}}}
    assert resumir_pokemon(bruto)["tipos"] == ["electric"]
    tipo = resumir_tipo({"damage_relations": {
        "double_damage_to": [{"name": "water"}], "half_damage_to": [],
        "no_damage_to": [{"name": "ground"}]}})
    assert tipo == {"dobro": ["water"], "metade": [], "sem_efeito": ["ground"]}
    fake = ClienteFake({"pikachu": bruto})
    dex_fake = Pokedex(cliente=fake)
    dex_fake.roster = lambda: ["pikachu"]
    poke = dex_fake.um("Pikachu")
    assert poke["nome"] == "pikachu" and len(fake.chamadas) == 1
    # Segunda vez vem da memória/cache, sem nova chamada.
    assert dex_fake.um("pikachu")["nome"] == "pikachu"
    assert len(fake.chamadas) == 1
    # Fora do roster: 404 sem tocar na rede.
    assert dex_fake.um("missingno-test") is None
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


def test_normalizar_nome_e_aliases():
    from pokedex import normalizar_nome
    assert normalizar_nome("Mr. Mime") == "mr-mime"
    assert normalizar_nome("Farfetch'd") == "farfetchd"
    assert normalizar_nome("Rotom Wash") == "rotom-wash"
    assert normalizar_nome("indeedee") == "indeedee-male"
    assert normalizar_nome("  Pyroar ") == "pyroar-male"


def test_cache_velho_nao_esconde_seed_nem_vaza_ilegal(tmp_path, monkeypatch):
    import json as _json
    import time as _time

    import pokedex
    monkeypatch.setattr(pokedex, "CACHE_DIR", tmp_path)
    ilegal = dict(POR_NOME["rillaboom"], nome="amoonguss", id=591)
    (tmp_path / "pokemon.json").write_text(_json.dumps(
        {"gravado_em": _time.time(), "dados": [ilegal]}), encoding="utf-8")
    nomes = [p["nome"] for p in Pokedex().todos()]
    assert len(nomes) == 288 and "amoonguss" not in nomes
    # Cache corrompido também é ignorado, sem 500.
    (tmp_path / "pokemon.json").write_text("{quebrado", encoding="utf-8")
    assert len(Pokedex().todos()) == 288


def test_counter_imunidade_vale_mais_que_resistencia():
    alvo = POR_NOME["pikachu"]  # STAB elétrico
    resultado = counters(alvo, TODOS, CHART, limite=288)
    por_nome = {c["nome"]: c for c in resultado}
    # Terra é imune a elétrico; planta só resiste.
    assert "imune ao STAB dele" in por_nome["excadrill"]["porque"]


def test_meta_so_roster_e_numeros_validos():
    dados = cliente.get("/api/meta").json()
    roster = set(dex.roster())
    usos = []
    for e in dados["entradas"]:
        assert e["nome"] in roster and e["id"]
        if e["sem_leitura"]:
            assert e["uso_pct"] is None and e["win_pct"] is None
        else:
            assert 0 <= e["uso_pct"] <= 100 and 0 <= e["win_pct"] <= 100
            assert e["leitura"]
            usos.append(e["uso_pct"])
    assert usos == sorted(usos, reverse=True)  # ordenado, sem leitura no fim


def test_ilegal_na_regulation_da_404_em_tudo():
    for nome in ("amoonguss", "flutter-mane", "mewtwo"):
        assert cliente.get(f"/api/pokemon/{nome}").status_code == 404
        assert cliente.get(f"/api/counter/{nome}").status_code == 404
        resp = cliente.post("/api/time", json={"nomes": [nome]})
        assert resp.status_code == 404
        assert "Regulation M-D" in resp.json()["detail"]


def test_busca_e_detalhe_com_nome_de_jogador():
    busca = cliente.get("/api/pokemon", params={"q": "rotom wash"}).json()
    assert [x["nome"] for x in busca["pokemon"]] == ["rotom-wash"]
    assert cliente.get("/api/pokemon/Mr. Mime").json()["nome"] == "mr-mime"
    assert cliente.get("/api/pokemon/indeedee").json()["nome"] == "indeedee-male"
    total = cliente.get("/api/pokemon").json()
    assert total["total"] == 288


def test_time_repetido_e_422():
    resp = cliente.post("/api/time",
                        json={"nomes": ["rillaboom", "Rillaboom"]})
    assert resp.status_code == 422


def test_saude_rota_desconhecida_e_docs():
    saude = cliente.get("/api/saude").json()
    assert saude == {"ok": True, "roster": 288, "roster_total": 288,
                     "tipos": 18}
    resp = cliente.get("/api/nao-existe")
    assert resp.status_code == 404 and resp.json()["detail"]
    assert cliente.get("/api/docs").status_code == 404


def test_lista_vem_com_gzip():
    resp = cliente.get("/api/pokemon",
                       headers={"Accept-Encoding": "gzip"})
    assert resp.headers.get("content-encoding") == "gzip"


def test_sprite_so_id_do_roster_e_animado_do_cache(tmp_path, monkeypatch):
    import pokedex
    monkeypatch.setattr(pokedex, "CACHE_DIR", tmp_path)
    pasta = tmp_path / "sprites-animados"
    pasta.mkdir()
    (pasta / "812.gif").write_bytes(b"GIF89a" + b"\x00" * 20)
    resp = cliente.get("/api/sprite-animado/812.gif")  # rillaboom
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "image/gif"
    # Mewtwo (150) e id inventado: 404 sem fetch externo.
    assert cliente.get("/api/sprite/150.png").status_code == 404
    assert cliente.get("/api/sprite-animado/150.gif").status_code == 404
