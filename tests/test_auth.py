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


def test_cadastro_login_logout_e_cookie_seguro(cliente):
    # Cadastro: resposta genérica, SEM sessão (anti-enumeração).
    resp = cliente.post("/api/auth/cadastro", json={
        "email": "miguel@teste.com", "senha": "senha-forte-123"})
    assert resp.status_code == 201 and resp.json()["ok"] is True
    assert "set-cookie" not in resp.headers
    assert cliente.get("/api/auth/eu").status_code == 401
    # Sessão só no login (sem provedor, conta não confirmada entra,
    # mas o estado honesto é email_confirmado=False).
    resp = cliente.post("/api/auth/login", json={
        "email": "miguel@teste.com", "senha": "senha-forte-123"})
    assert resp.status_code == 200
    assert resp.json()["email_confirmado"] is False
    cookie = resp.headers.get("set-cookie", "")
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
    # Cadastro duplicado: MESMA resposta do cadastro novo (status,
    # corpo, sem cookie) — não enumera e-mails cadastrados.
    dup = cliente.post("/api/auth/cadastro", json={
        "email": "miguel@teste.com", "senha": "outra-senha-456"})
    novo = cliente.post("/api/auth/cadastro", json={
        "email": "nova@teste.com", "senha": "outra-senha-456"})
    assert dup.status_code == novo.status_code == 201
    assert dup.json() == novo.json()
    assert "set-cookie" not in dup.headers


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
    monkeypatch.setenv("POKEGG_SESSION_SECRET", "curto")
    with pytest.raises(RuntimeError):
        auth._segredo()
    monkeypatch.setenv("POKEGG_SESSION_SECRET", "segredo-de-teste-com-mais-de-32-chars")
    assert auth._segredo() == b"segredo-de-teste-com-mais-de-32-chars"
    assert os.environ.get("POKEGG_SESSION_SECRET") == "segredo-de-teste-com-mais-de-32-chars"


def test_sprite_local_e_meta_sem_url_externa(cliente):
    meta = cliente.get("/api/meta").json()
    assert all(e["sprite"].startswith("/api/sprite/") for e in meta["entradas"])
    assert cliente.get("/api/sprite/99999.png").status_code == 404


def test_time_salvo_com_nome_canonico_e_sem_repetir_alias(cliente):
    cadastrar(cliente)
    resp = cliente.post("/api/times", json={
        "nome": "Canonico", "nomes": ["Mr. Mime", "Rotom Wash", "indeedee"]})
    assert resp.status_code == 201
    assert resp.json()["nomes"] == ["mr-mime", "rotom-wash", "indeedee-male"]
    # Mesmo Pokémon por alias também é repetição.
    resp = cliente.post("/api/times", json={
        "nome": "Repete", "nomes": ["indeedee", "indeedee-male"]})
    assert resp.status_code == 422
    # Ilegal na Regulation não salva.
    resp = cliente.post("/api/times", json={
        "nome": "Ilegal", "nomes": ["amoonguss"]})
    assert resp.status_code == 404


def test_limite_de_times_salvos(cliente, monkeypatch):
    import auth
    monkeypatch.setattr(auth, "MAX_TIMES_POR_USUARIO", 2)
    cadastrar(cliente)
    for i in range(2):
        resp = cliente.post("/api/times", json={
            "nome": f"T{i}", "nomes": ["gengar"]})
        assert resp.status_code == 201
    resp = cliente.post("/api/times", json={"nome": "T3", "nomes": ["gengar"]})
    assert resp.status_code == 409


def test_cadastro_rejeita_email_e_senha_invalidos(cliente):
    for email in ("a..b@teste.com", ".a@teste.com", "a@teste", "a b@teste.com"):
        resp = cliente.post("/api/auth/cadastro",
                            json={"email": email, "senha": "senha-forte-123"})
        assert resp.status_code == 422, email
    resp = cliente.post("/api/auth/cadastro",
                        json={"email": "a@teste.com", "senha": "        "})
    assert resp.status_code == 422


def test_rate_limit_tem_retry_after_e_sprite_tem_balde_proprio(cliente, monkeypatch):
    monkeypatch.setitem(seguranca.LIMITES, "auth", (1, 300))
    cliente.post("/api/auth/login",
                 json={"email": "a@teste.com", "senha": "senha-errada-1"})
    resp = cliente.post("/api/auth/login",
                        json={"email": "a@teste.com", "senha": "senha-errada-1"})
    assert resp.status_code == 429
    assert int(resp.headers["retry-after"]) > 0
    # Sprite não consome o balde geral nem o de auth.
    assert cliente.get("/api/sprite/99999.png").status_code == 404


def test_ip_atras_de_proxy_so_com_confianca(cliente, monkeypatch):
    from types import SimpleNamespace

    req = SimpleNamespace(
        headers={"x-forwarded-for": "1.2.3.4, 203.0.113.9"},
        client=SimpleNamespace(host="10.0.0.1"))
    monkeypatch.delenv("POKEGG_TRUST_PROXY", raising=False)
    assert seguranca.ip_do_cliente(req) == "10.0.0.1"
    monkeypatch.setenv("POKEGG_TRUST_PROXY", "1")
    # Edge do Railway sobrescreve os headers: X-Real-IP manda; no
    # X-Forwarded-For o cliente é o PRIMEIRO (depois vêm hops internos).
    assert seguranca.ip_do_cliente(req) == "1.2.3.4"
    req.headers["x-real-ip"] = "198.51.100.7"
    assert seguranca.ip_do_cliente(req) == "198.51.100.7"
    req.headers["x-real-ip"] = "lixo"
    req.headers["x-forwarded-for"] = "lixo"
    assert seguranca.ip_do_cliente(req) == "10.0.0.1"
