"""Front: nomes capitalizados, sprite animado c/ fallback, disclaimer intacto."""
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

FRONT = Path(__file__).parent.parent / "frontend"


sys.path.insert(0, str(Path(__file__).parent.parent / "backend"))


@pytest.fixture(scope="module")
def cliente():
    import main
    return TestClient(main.app)


def test_nome_bonito_capitaliza():
    node = shutil.which("node")
    if not node:
        pytest.skip("node indisponível")
    casos = {
        "rillaboom": "Rillaboom", "mr-mime": "Mr. Mime", "mr-rime": "Mr. Rime",
        "farfetchd": "Farfetch'd", "sirfetchd": "Sirfetch'd", "ho-oh": "Ho-Oh",
        "porygon-z": "Porygon-Z", "kommo-o": "Kommo-o", "type-null": "Type: Null",
        "raichu-alola": "Raichu de Alola", "slowbro-galar": "Slowbro de Galar",
        "arcanine-hisui": "Arcanine de Hisui",
        "tauros-paldea-blaze-breed": "Tauros de Paldea (Blaze)",
        "meowstic-male": "Meowstic ♂", "indeedee-female": "Indeedee ♀",
        "maushold-family-of-four": "Maushold Family of Four",
        "toxtricity-low-key": "Toxtricity Low Key",
        "grassy-surge": "Grassy Surge", "": "",
    }
    script = (
        "global.window={matchMedia:()=>({matches:false})};"
        "global.document={querySelector:()=>null,addEventListener:()=>{}};"
        f"const fs=require('fs');eval(fs.readFileSync({str(FRONT / 'js/comum.js')!r},'utf8')"
        ".replace('montarNavConta();','')+';globalThis.nomeBonito=nomeBonito');"
        f"const casos={json.dumps(list(casos))};"
        "console.log(JSON.stringify(casos.map(nomeBonito)));"
    )
    saida = subprocess.run([node, "-e", script], capture_output=True, text=True, timeout=30)
    assert saida.returncode == 0, saida.stderr
    assert json.loads(saida.stdout) == list(casos.values())


def test_todas_paginas_com_disclaimer_e_sem_nome_minusculo():
    for html in FRONT.glob("*.html"):
        texto = html.read_text(encoding="utf-8")
        assert "sem afiliação" in texto, html.name
        assert "rillaboom, heatran" not in texto, html.name
        assert 'lang="pt-BR"' in texto, html.name


def test_cloudflare_analytics_snippet_e_csp(cliente):
    """Beacon oficial em todas as páginas + CSP exata, sem wildcard."""
    import seguranca
    snippet = ("<!-- Cloudflare Web Analytics --><script defer "
               "src='https://static.cloudflareinsights.com/beacon.min.js' "
               "data-cf-beacon='{\"token\": "
               "\"51a68c5c7833488abd1bcf1a4608bd09\"}'></script>")
    paginas = sorted(FRONT.glob("*.html"))
    assert paginas
    for html in paginas:
        assert html.read_text(encoding="utf-8").count(snippet) == 1, html.name
    diretivas = {}
    for parte in seguranca.CSP.split(";"):
        nome, _, fontes = parte.strip().partition(" ")
        diretivas[nome] = fontes.split()
    assert diretivas["script-src"] == [
        "'self'", "https://static.cloudflareinsights.com/beacon.min.js"]
    assert diretivas["connect-src"] == [
        "'self'", "https://cloudflareinsights.com"]
    assert "*" not in seguranca.CSP
    # O header servido é o mesmo CSP, e a privacidade avisa do analytics.
    assert cliente.get("/").headers["content-security-policy"] == seguranca.CSP
    privacidade = (FRONT / "privacidade.html").read_text(encoding="utf-8")
    assert "Cloudflare Web Analytics" in privacidade
    assert "sem analytics de terceiros" not in privacidade


def test_meta_traz_id_para_sprite_animado(cliente):
    meta = cliente.get("/api/meta").json()
    assert meta["entradas"] and all(e["id"] for e in meta["entradas"])


def test_sprite_animado_id_invalido_404(cliente):
    assert cliente.get("/api/sprite-animado/99999.gif").status_code == 404
    assert cliente.get("/api/sprite/99999.png").status_code == 404
