"""Gera o seed versionado a partir da PokéAPI: python backend/seed.py

Reaproveita entradas válidas já no seed (só busca o que falta no roster),
com poucas conexões em paralelo e retry. Se faltar alguém no fim, NÃO
sobrescreve o seed e sai com erro — seed incompleto nunca entra no repo.
"""
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from logic import TODOS_TIPOS  # noqa: E402
from pokedex import (NOME_NA_POKEAPI, SEED_DIR, Pokedex, _cache_fresco,  # noqa: E402
                     _chart_valido, _gravar_cache, _ler_json, poke_valido,
                     resumir_pokemon, resumir_tipo)

dex = Pokedex()


def _com_retry(caminho, tentativas=3):
    ultimo = None
    for i in range(tentativas):
        try:
            return dex._buscar(caminho)
        except Exception as exc:  # rede/5xx: espera e tenta de novo
            ultimo = exc
            time.sleep(2 * (i + 1))
    raise ultimo


def _gravar_atomico(caminho, dados):
    tmp = caminho.with_suffix(".tmp")
    tmp.write_text(json.dumps(dados, ensure_ascii=False, indent=1),
                   encoding="utf-8")
    tmp.replace(caminho)


def main():
    SEED_DIR.mkdir(parents=True, exist_ok=True)
    tipos = _ler_json(SEED_DIR / "tipos.json")
    if not _chart_valido(tipos):
        tipos = {t: resumir_tipo(_com_retry(f"/type/{t}")) for t in TODOS_TIPOS}
        _gravar_atomico(SEED_DIR / "tipos.json", tipos)
    print(f"tipos: {len(tipos)}")

    roster = dex.roster()
    existentes = {}
    bruto = _ler_json(SEED_DIR / "pokemon.json")
    if isinstance(bruto, list):
        existentes = {p["nome"]: p for p in bruto
                      if poke_valido(p) and p["nome"] in set(roster)}
    faltam = [n for n in roster if n not in existentes]
    print(f"roster: {len(roster)} | já no seed: {len(existentes)} | "
          f"buscar: {len(faltam)}")

    def buscar(nome):
        cacheado = _cache_fresco(f"poke-{nome}")
        if poke_valido(cacheado) and cacheado["nome"] == nome:
            return nome, cacheado
        poke = resumir_pokemon(
            _com_retry(f"/pokemon/{NOME_NA_POKEAPI.get(nome, nome)}"))
        if poke["nome"] == NOME_NA_POKEAPI.get(nome):
            poke["nome"] = nome
        if poke["nome"] != nome or not poke_valido(poke):
            raise ValueError(f"resposta inesperada para {nome}: {poke['nome']}")
        _gravar_cache(f"poke-{nome}", poke)  # falha parcial não refaz tudo
        return nome, poke

    falhas = []
    if faltam:
        with ThreadPoolExecutor(max_workers=6) as pool:
            for nome, resultado in zip(faltam, pool.map(
                    lambda n: _tentar(buscar, n), faltam)):
                if resultado is None:
                    falhas.append(nome)
                else:
                    existentes[nome] = resultado
                    print("ok", nome)
    if falhas or len(existentes) != len(roster):
        print(f"ERRO: faltaram {sorted(falhas)} — seed NÃO foi sobrescrito",
              file=sys.stderr)
        return 1
    _gravar_atomico(SEED_DIR / "pokemon.json",
                    [existentes[n] for n in roster])
    print(f"pokemon: {len(roster)} (roster completo)")
    return 0


def _tentar(funcao, nome):
    try:
        return funcao(nome)[1]
    except Exception as exc:
        print(f"FALHOU {nome}: {exc}", file=sys.stderr)
        return None


if __name__ == "__main__":
    sys.exit(main())
