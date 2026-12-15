"""Testes de login, times salvos, rate limiting e headers de segurança."""
import os
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parent.parent / "backend"))

import main  # noqa: E402
import seguranca  # noqa: E402


@pytest.fixture()
def cliente(tmp_path, monkeypatch):
    monkeypatch.setenv("POKEGG_DB_PATH", str(tmp_path / "teste.sqlite3"))
    seguranca.limpar_janelas()
    with TestClient(main.app) as c:
        yield c
    seguranca.limpar_janelas()


def cadastrar(cliente, email="miguel@teste.com", senha="senha-forte-123"):
    return cliente.post("/api/auth/cadastro", json={"email": email, "senha": senha})


def test_cadastro_login_logout_e_cookie_seguro(cliente):
    resp = cadastrar(cliente)
    assert resp.status_code == 201 and resp.json()["email"] == "miguel@teste.com"
    cookie = resp.headers["set-cookie"]
    assert "pokegg_sessao=" in cookie and "HttpOnly" in cookie
    assert "SameSite=lax" in cookie and "Max-Age=604800" in cookie
    assert cliente.get("/api/auth/eu").json()["email"] == "miguel@teste.com"
    assert cliente.post("/api/auth/logout").status_code == 200
    assert cliente.get("/api/auth/eu").status_code == 401
    # Login de novo com a mesma senha funciona.
    resp = cliente.post("/api/auth/login",
                        json={"email": "MIGUEL@teste.com", "senha": "senha-forte-123"})
    assert resp.status_code == 200
    assert cliente.get("/api/auth/eu").status_code == 200


def test_login_nao_vaza_existencia_do_email(cliente):
    cadastrar(cliente)
    cliente.post("/api/auth/logout")
    errada = cliente.post("/api/auth/login",
                          json={"email": "miguel@teste.com", "senha": "senha-errada-1"})
    inexistente = cliente.post("/api/auth/login",
                               json={"email": "ninguem@teste.com", "senha": "senha-errada-1"})
    assert errada.status_code == inexistente.status_code == 401
    assert errada.json() == inexistente.json() == {"detail": "E-mail ou senha incorretos."}
    # Cadastro duplicado também é genérico.
    dup = cadastrar(cliente)
    assert dup.status_code == 409 and "já" not in dup.json()["detail"].split("Se ")[0]


def test_validacao_de_credenciais(cliente):
    assert cliente.post("/api/auth/cadastro",
                        json={"email": "nao-e-email", "senha": "senha-forte-123"}).status_code == 422
    assert cliente.post("/api/auth/cadastro",
                        json={"email": "a@teste.com", "senha": "curta"}).status_code == 422


def test_times_salvos_isolados_por_usuario(cliente):
    cadastrar(cliente)
    resp = cliente.post("/api/times", json={
        "nome": "Time M-D", "nomes": ["rillaboom", "heatran", "incineroar"]})
    assert resp.status_code == 201
    time_id = resp.json()["id"]
    assert [t["nome"] for t in cliente.get("/api/times").json()["times"]] == ["Time M-D"]
    assert cliente.get(f"/api/times/{time_id}").json()["nomes"][0] == "rillaboom"
    # Outro usuário não vê, não abre e não exclui (404, sem vazar existência).
    cliente.post("/api/auth/logout")
    cadastrar(cliente, email="outra@teste.com")
    assert cliente.get("/api/times").json()["times"] == []
    assert cliente.get(f"/api/times/{time_id}").status_code == 404
    assert cliente.delete(f"/api/times/{time_id}").status_code == 404
    # Dono exclui.
    cliente.post("/api/auth/logout")
    cliente.post("/api/auth/login",
                 json={"email": "miguel@teste.com", "senha": "senha-forte-123"})
    assert cliente.delete(f"/api/times/{time_id}").status_code == 200
    assert cliente.get("/api/times").json()["times"] == []


def test_times_exigem_login_e_validam(cliente):
    assert cliente.get("/api/times").status_code == 401
    assert cliente.post("/api/times",
                        json={"nome": "x", "nomes": ["rillaboom"]}).status_code == 401
    cadastrar(cliente)
    assert cliente.post("/api/times", json={
        "nome": "repete", "nomes": ["rillaboom", "rillaboom"]}).status_code == 422
    assert cliente.post("/api/times", json={
        "nome": "fantasma", "nomes": ["nao-existe-xyz"]}).status_code == 404
    assert cliente.post("/api/times", json={
        "nome": "grande", "nomes": ["rillaboom"] * 7}).status_code == 422
    assert cliente.post("/api/times", json={
        "nome": "  ", "nomes": ["rillaboom"]}).status_code == 422


def test_excluir_conta_apaga_times_e_sessao(cliente):
    cadastrar(cliente)
    cliente.post("/api/times", json={"nome": "Tchau", "nomes": ["gengar"]})
    # Senha errada não exclui.
    assert cliente.request("DELETE", "/api/auth/conta",
                           json={"senha": "errada-123"}).status_code == 401
    assert cliente.request("DELETE", "/api/auth/conta",
                           json={"senha": "senha-forte-123"}).status_code == 200
    assert cliente.get("/api/auth/eu").status_code == 401
    # Conta sumiu: login falha e dá para cadastrar de novo do zero.
    assert cliente.post("/api/auth/login", json={
        "email": "miguel@teste.com", "senha": "senha-forte-123"}).status_code == 401
    assert cadastrar(cliente).status_code == 201
    assert cliente.get("/api/times").json()["times"] == []


def test_rate_limit_login(cliente, monkeypatch):
    monkeypatch.setitem(seguranca.LIMITES, "auth", (3, 300))
    for _ in range(3):
        resp = cliente.post("/api/auth/login",
                            json={"email": "a@teste.com", "senha": "senha-errada-1"})
        assert resp.status_code == 401
    resp = cliente.post("/api/auth/login",
                        json={"email": "a@teste.com", "senha": "senha-errada-1"})
    assert resp.status_code == 429


def test_headers_de_seguranca(cliente):
    for caminho in ("/", "/api/meta", "/login.html", "/privacidade.html"):
        resp = cliente.get(caminho)
        assert resp.status_code == 200, caminho
        h = resp.headers
        assert "default-src 'self'" in h["content-security-policy"]
        assert "img-src 'self'" in h["content-security-policy"]
        assert h["strict-transport-security"].startswith("max-age=")
        assert h["cross-origin-opener-policy"] == "same-origin"
        assert h["cross-origin-resource-policy"] == "same-origin"
        assert h["x-content-type-options"] == "nosniff"
        assert h["x-frame-options"] == "DENY"
        assert h["referrer-policy"] == "strict-origin-when-cross-origin"
    assert cliente.get("/api/meta").headers["cache-control"] == "no-store"
    assert cliente.get("/.well-known/security.txt").status_code == 200


def test_csrf_origem_estranha_recusada(cliente):
    resp = cliente.post("/api/auth/login",
                        json={"email": "a@teste.com", "senha": "senha-forte-123"},
                        headers={"Origin": "https://site-malicioso.example"})
    assert resp.status_code == 403


def test_paginas_novas_servidas(cliente):
    for caminho in ("/login.html", "/privacidade.html", "/termos.html"):
        resp = cliente.get(caminho)
        assert resp.status_code == 200 and "Poke" in resp.text
    assert "Excluir minha conta" in cliente.get("/login.html").text
    assert "LGPD" in cliente.get("/privacidade.html").text


def test_segredo_obrigatorio_em_producao(monkeypatch):
    import auth
    monkeypatch.setenv("POKEGG_ENV", "production")
    monkeypatch.delenv("POKEGG_SESSION_SECRET", raising=False)
    with pytest.raises(RuntimeError):
        auth._segredo()
    monkeypatch.setenv("POKEGG_SESSION_SECRET", "segredo-de-teste")
    assert auth._segredo() == b"segredo-de-teste"
    assert os.environ.get("POKEGG_SESSION_SECRET") == "segredo-de-teste"


def test_sprite_local_e_meta_sem_url_externa(cliente):
    meta = cliente.get("/api/meta").json()
    assert all(e["sprite"].startswith("/api/sprite/") for e in meta["entradas"])
    assert cliente.get("/api/sprite/99999.png").status_code == 404
