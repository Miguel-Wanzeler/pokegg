"""Correções da avaliação de segurança 2026-12-15 (lacunas restantes)."""
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parent.parent / "backend"))

import auth  # noqa: E402
import main  # noqa: E402
import seguranca  # noqa: E402


@pytest.fixture()
def cliente(tmp_path, monkeypatch):
    monkeypatch.setenv("POKEGG_DB_PATH", str(tmp_path / "teste.sqlite3"))
    for chave in ("RAILWAY_ENVIRONMENT", "RAILWAY_PUBLIC_DOMAIN",
                  "POKEGG_TRUST_PROXY", "POKEGG_ENV"):
        monkeypatch.delenv(chave, raising=False)
    monkeypatch.setenv("POKEGG_ENV", "development")
    seguranca.limpar_janelas()
    with TestClient(main.app) as c:
        yield c
    seguranca.limpar_janelas()


def cadastrar(cliente, email="miguel@teste.com", senha="senha-forte-123"):
    resp = cliente.post("/api/auth/cadastro",
                        json={"email": email, "senha": senha})
    cliente.post("/api/auth/login", json={"email": email, "senha": senha})
    return resp


def test_422_nao_ecoa_senha(cliente):
    r = cliente.post("/api/auth/cadastro",
                     json={"email": "a@teste.com", "senha": "curta"})
    assert r.status_code == 422
    assert "curta" not in r.text and "input" not in r.text


def test_corpo_grande_demais_413_com_headers(cliente):
    r = cliente.post("/api/auth/cadastro",
                     content=b'{"email":"a@teste.com","senha":"'
                     + b"x" * 300_000 + b'"}',
                     headers={"content-type": "application/json"})
    assert r.status_code == 413
    assert r.headers["x-content-type-options"] == "nosniff"


def test_trava_por_conta_no_login(cliente):
    cadastrar(cliente)
    cliente.post("/api/auth/logout")
    seguranca.limpar_rate_limit()
    for _ in range(10):
        r = cliente.post("/api/auth/login", json={
            "email": "miguel@teste.com", "senha": "errada-12345"})
        assert r.status_code == 401
    seguranca.limpar_rate_limit()  # IPs novos; trava por conta fica
    r = cliente.post("/api/auth/login", json={
        "email": "miguel@teste.com", "senha": "senha-forte-123"})
    assert r.status_code == 429


def test_trocar_senha_revoga_outras_sessoes(cliente):
    cadastrar(cliente)
    outro = TestClient(main.app)
    outro.post("/api/auth/login", json={
        "email": "miguel@teste.com", "senha": "senha-forte-123"})
    assert outro.get("/api/auth/eu").status_code == 200
    r = cliente.post("/api/auth/trocar-senha", json={
        "senha_atual": "senha-forte-123", "nova_senha": "outra-senha-456"})
    assert r.status_code == 200
    assert cliente.get("/api/auth/eu").status_code == 200  # sessão nova
    assert outro.get("/api/auth/eu").status_code == 401  # revogada
    assert auth.autenticar("miguel@teste.com", "senha-forte-123") is None
    assert auth.autenticar("miguel@teste.com", "outra-senha-456")


def test_sair_de_tudo_e_exportar(cliente):
    cadastrar(cliente)
    cliente.post("/api/times", json={"nome": "Time A",
                                     "nomes": ["pikachu"]})
    dados = cliente.get("/api/auth/exportar").json()
    assert dados["email"] == "miguel@teste.com"
    assert dados["times"][0]["nome"] == "Time A"
    assert cliente.post("/api/auth/sair-de-tudo").status_code == 200
    assert cliente.get("/api/auth/eu").status_code == 401
    assert cliente.get("/api/auth/exportar").status_code == 401


def test_producao_automatica_no_railway(cliente, monkeypatch):
    assert seguranca.eh_producao() is False
    monkeypatch.setenv("RAILWAY_ENVIRONMENT", "production")
    assert seguranca.eh_producao() is True
    assert auth.eh_producao() is True
    assert main._cookie_seguro() is True
    # Sem segredo forte, produção recusa (não usa o fallback público).
    monkeypatch.delenv("POKEGG_SESSION_SECRET", raising=False)
    with pytest.raises(RuntimeError):
        auth._segredo()
    # X-Forwarded-For do edge vale sem POKEGG_TRUST_PROXY manual.
    class Req:
        headers = {"x-forwarded-for": "1.2.3.4, 203.0.113.9",
                   "x-real-ip": "1.2.3.4"}
        client = type("C", (), {"host": "10.0.0.1"})()
    # X-Real-IP do edge (Railway sobrescreve), não o hop interno final.
    assert seguranca.ip_do_cliente(Req()) == "1.2.3.4"
    monkeypatch.setenv("POKEGG_TRUST_PROXY", "0")  # força desligar
    assert seguranca.ip_do_cliente(Req()) == "10.0.0.1"
