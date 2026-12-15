"""Gera o seed versionado a partir da PokéAPI: python backend/seed.py"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from logic import TODOS_TIPOS  # noqa: E402
from pokedex import SEED_DIR, Pokedex, resumir_pokemon, resumir_tipo  # noqa: E402


def main():
    dex = Pokedex()
    SEED_DIR.mkdir(parents=True, exist_ok=True)
    tipos = {t: resumir_tipo(dex._buscar(f"/type/{t}")) for t in TODOS_TIPOS}
    (SEED_DIR / "tipos.json").write_text(
        json.dumps(tipos, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"tipos: {len(tipos)}")
    pokemon = []
    for nome in dex.roster():
        pokemon.append(resumir_pokemon(dex._buscar(f"/pokemon/{nome}")))
        print("ok", nome)
    (SEED_DIR / "pokemon.json").write_text(
        json.dumps(pokemon, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"pokemon: {len(pokemon)}")


if __name__ == "__main__":
    main()
