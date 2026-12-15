"""Auditoria de segurança + reavaliação JWT/2FA/e-mail (2026-12-15)."""
import sqlite3
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parent.parent / "backend"))

import auth  # noqa: E402
import backup  # noqa: E402
import email_envio  # noqa: E402
import main  # noqa: E402
import pokedex  # noqa: E402
import seguranca  # noqa: E402

SENHA = "senha-forte-123"


@pytest.fixture()
def cliente(tmp_path, monkeypatch):
    monkeypatch.setenv("POKEGG_DB_PATH", str(tmp_path / "teste.sqlite3"))
    for chave in ("RAILWAY_ENVIRONMENT", "RAILWAY_PUBLIC_DOMAIN",
                  "POKEGG_TRUST_PROXY", "POKEGG_ENV", "POKEGG_COOKIE_SECURE",
                  "POKEGG_EXIGIR_EMAIL_CONFIRMADO", "POKEGG_SMTP_HOST",
                  "POKEGG_SMTP_FROM", "POKEGG_PUBLIC_URL"):
        monkeypatch.delenv(chave, raising=False)
    monkeypatch.setenv("POKEGG_ENV", "development")
    seguranca.limpar_janelas()
    with TestClient(main.app) as c:
        yield c
    seguranca.limpar_janelas()


def cadastrar(cliente, email="miguel@teste.com", senha=SENHA):
    resp = cliente.post("/api/auth/cadastro",
                        json={"email": email, "senha": senha})
    cliente.post("/api/auth/login", json={"email": email, "senha": senha})
    return resp


def test_cookie_host_prefix_em_https(cliente, monkeypatch):
    monkeypatch.setenv("POKEGG_COOKIE_SECURE", "1")
    cadastrar(cliente)
    resp = cliente.post("/api/auth/login", json={
        "email": "miguel@teste.com", "senha": SENHA})
    cookie = resp.headers["set-cookie"]
    assert "__Host-pokegg_sessao=" in cookie
    assert "Secure" in cookie and "HttpOnly" in cookie
    # Cookie com nome antigo (plantável por subdomínio) não autentica.
    token = cookie.split("__Host-pokegg_sessao=")[1].split(";")[0]
    outro = TestClient(main.app)
    outro.cookies.set("pokegg_sessao", token)
    assert outro.get("/api/auth/eu").status_code == 401


def test_csrf_sec_fetch_e_content_type(cliente):
    cadastrar(cliente)
    r = cliente.post("/api/times", json={"nome": "X", "nomes": ["gengar"]},
                     headers={"Sec-Fetch-Site": "cross-site"})
    assert r.status_code == 403
    r = cliente.post("/api/times", json={"nome": "X", "nomes": ["gengar"]},
                     headers={"Sec-Fetch-Site": "same-site"})
    assert r.status_code == 403
    # Form simples de outro site não manda JSON: corpo não-JSON é 415.
    r = cliente.post("/api/times", content='{"nome":"X","nomes":["gengar"]}',
                     headers={"Content-Type": "text/plain"})
    assert r.status_code == 415
    r = cliente.post("/api/times", json={"nome": "X", "nomes": ["gengar"]},
                     headers={"Sec-Fetch-Site": "same-origin"})
    assert r.status_code == 201


def test_senha_comum_e_troca_igual_recusadas(cliente):
    assert cadastrar(cliente, senha="senha123").status_code == 422
    assert cadastrar(cliente).status_code == 201
    r = cliente.post("/api/auth/trocar-senha",
                     json={"senha_atual": SENHA, "nova_senha": SENHA})
    assert r.status_code == 422


def test_trava_progressiva_tambem_na_confirmacao_de_senha(cliente):
    cadastrar(cliente)
    seguranca.limpar_rate_limit()
    for _ in range(10):
        r = cliente.request("DELETE", "/api/auth/conta",
                            json={"senha": "errada-12345"})
        assert r.status_code == 401
    seguranca.limpar_rate_limit()  # IPs novos; trava por conta fica
    r = cliente.request("DELETE", "/api/auth/conta", json={"senha": SENHA})
    assert r.status_code == 429  # trava por conta, não só por IP
    assert cliente.get("/api/auth/eu").status_code == 200


def test_argon2id_parametros_rfc9106(cliente, tmp_path):
    cadastrar(cliente)
    con = sqlite3.connect(tmp_path / "teste.sqlite3")
    hash_guardado = con.execute("SELECT senha_hash FROM usuarios").fetchone()[0]
    assert hash_guardado.startswith("$argon2id$v=19$m=65536,t=3,p=4$")


def test_sessoes_listar_e_revogar(cliente):
    cadastrar(cliente)
    outro = TestClient(main.app)
    outro.post("/api/auth/login", json={"email": "miguel@teste.com",
                                        "senha": SENHA},
               headers={"User-Agent": "AparelhoTeste/1.0"})
    sessoes = cliente.get("/api/auth/sessoes").json()["sessoes"]
    assert len(sessoes) == 2
    assert sum(s["atual"] for s in sessoes) == 1
    alheia = [s for s in sessoes if not s["atual"]][0]
    assert alheia["user_agent"] == "AparelhoTeste/1.0"
    assert cliente.delete(f"/api/auth/sessoes/{alheia['id']}").status_code == 200
    assert outro.get("/api/auth/eu").status_code == 401
    assert cliente.get("/api/auth/eu").status_code == 200
    # Id inventado / de outro usuário: 404.
    assert cliente.delete("/api/auth/sessoes/0123456789abcdef").status_code == 404


def test_2fa_totp_completo_com_anti_replay_e_recuperacao(cliente, monkeypatch):
    monkeypatch.setitem(seguranca.LIMITES, "auth", (100, 300))
    cadastrar(cliente)
    assert cliente.post("/api/auth/2fa/iniciar",
                        json={"senha": "errada-12345"}).status_code == 401
    inicio = cliente.post("/api/auth/2fa/iniciar", json={"senha": SENHA})
    assert inicio.status_code == 200
    segredo = inicio.json()["segredo"]
    assert inicio.json()["otpauth"].startswith("otpauth://totp/PokeGG:")
    assert cliente.post("/api/auth/2fa/confirmar",
                        json={"codigo": "000000"}).status_code == 401
    codigo, _ = auth.codigo_totp(segredo)
    conf = cliente.post("/api/auth/2fa/confirmar", json={"codigo": codigo})
    assert conf.status_code == 200
    recuperacao = conf.json()["codigos_recuperacao"]
    assert len(recuperacao) == 8
    assert cliente.get("/api/auth/eu").json()["dois_fatores_ativo"] is True
    # Login agora pede o segundo fator e NÃO cria sessão só com a senha.
    cliente.post("/api/auth/logout")
    login = cliente.post("/api/auth/login",
                         json={"email": "miguel@teste.com", "senha": SENHA})
    assert login.json()["precisa_2fa"] is True
    assert cliente.get("/api/auth/eu").status_code == 401
    desafio = login.json()["desafio"]
    # Replay do código usado na ativação: recusado.
    r = cliente.post("/api/auth/login/2fa",
                     json={"desafio": desafio, "codigo": codigo})
    assert r.status_code == 401
    # Código de recuperação entra (uma vez só).
    r = cliente.post("/api/auth/login/2fa",
                     json={"desafio": desafio, "codigo": recuperacao[0]})
    assert r.status_code == 200
    assert cliente.get("/api/auth/eu").status_code == 200
    # Desativar exige senha + código válido.
    assert cliente.post("/api/auth/2fa/desativar",
                        json={"senha": SENHA, "codigo": "000000"}).status_code == 401
    r = cliente.post("/api/auth/2fa/desativar",
                     json={"senha": SENHA, "codigo": recuperacao[1]})
    assert r.status_code == 200
    cliente.post("/api/auth/logout")
    login = cliente.post("/api/auth/login",
                         json={"email": "miguel@teste.com", "senha": SENHA})
    assert login.status_code == 200 and "precisa_2fa" not in login.json()


def test_recuperacao_sem_provedor_nao_envia_nem_enumera(cliente):
    cadastrar(cliente)
    cliente.post("/api/auth/logout")
    existe = cliente.post("/api/auth/recuperar-senha",
                          json={"email": "miguel@teste.com"})
    nao_existe = cliente.post("/api/auth/recuperar-senha",
                              json={"email": "ninguem@teste.com"})
    assert existe.status_code == nao_existe.status_code == 202
    assert existe.json() == nao_existe.json()
    assert email_envio.configurado() is False
    r = cliente.post("/api/auth/redefinir-senha",
                     json={"token": "token-inventado",
                           "nova_senha": "outra-senha-456"})
    assert r.status_code == 400


def test_recuperacao_e_confirmacao_com_provedor(cliente, monkeypatch):
    enviados = {}
    monkeypatch.setattr(email_envio, "configurado", lambda: True)
    monkeypatch.setattr(email_envio, "enviar_confirmacao",
                        lambda email, token: enviados.update(confirmacao=token))
    monkeypatch.setattr(email_envio, "enviar_recuperacao",
                        lambda email, token: enviados.update(recuperacao=token))
    monkeypatch.setattr(email_envio, "enviar_aviso_cadastro_existente",
                        lambda email: enviados.update(aviso=email))
    # Cadastro com provedor: sem sessão; login barrado até confirmar.
    resp = cliente.post("/api/auth/cadastro", json={
        "email": "miguel@teste.com", "senha": SENHA})
    assert resp.status_code == 201 and "set-cookie" not in resp.headers
    login = cliente.post("/api/auth/login", json={
        "email": "miguel@teste.com", "senha": SENHA})
    assert login.status_code == 403
    assert cliente.get("/api/auth/eu").status_code == 401
    # Reenvio público genérico (mesma resposta p/ e-mail sem conta).
    r1 = cliente.post("/api/auth/reenviar-confirmacao",
                      json={"email": "miguel@teste.com"})
    r2 = cliente.post("/api/auth/reenviar-confirmacao",
                      json={"email": "ninguem@teste.com"})
    assert r1.status_code == r2.status_code == 202
    assert r1.json() == r2.json()
    r = cliente.post("/api/auth/confirmar-email",
                     json={"token": enviados["confirmacao"]})
    assert r.status_code == 200
    # Token de confirmação é uso único.
    assert cliente.post("/api/auth/confirmar-email",
                        json={"token": enviados["confirmacao"]}).status_code == 400
    # Confirmado: login libera sessão.
    assert cliente.post("/api/auth/login", json={
        "email": "miguel@teste.com", "senha": SENHA}).status_code == 200
    assert cliente.get("/api/auth/eu").json()["email_confirmado"] is True
    # Cadastro duplicado: resposta idêntica, dono avisado por e-mail.
    dup = cliente.post("/api/auth/cadastro", json={
        "email": "miguel@teste.com", "senha": "outra-senha-456"})
    assert dup.status_code == 201 and dup.json() == resp.json()
    assert enviados.get("aviso") == "miguel@teste.com"
    # Recuperação: token uso único, sessões revogadas, senha nova vale.
    cliente.post("/api/auth/recuperar-senha", json={"email": "miguel@teste.com"})
    token = enviados["recuperacao"]
    # Senha igual/derivada do e-mail é recusada SEM gastar o token.
    assert cliente.post("/api/auth/redefinir-senha", json={
        "token": token, "nova_senha": "miguel@teste.com"}).status_code == 422
    assert cliente.post("/api/auth/redefinir-senha", json={
        "token": token, "nova_senha": "miguel-123456"}).status_code == 422
    r = cliente.post("/api/auth/redefinir-senha",
                     json={"token": token, "nova_senha": "outra-senha-456"})
    assert r.status_code == 200
    assert cliente.get("/api/auth/eu").status_code == 401  # sessão revogada
    assert cliente.post("/api/auth/redefinir-senha",
                        json={"token": token,
                              "nova_senha": "terceira-senha-789"}).status_code == 400
    assert cliente.post("/api/auth/login",
                        json={"email": "miguel@teste.com",
                              "senha": "outra-senha-456"}).status_code == 200


def test_exportacao_sem_segredos(cliente):
    cadastrar(cliente)
    dados = cliente.get("/api/auth/exportar").json()
    assert dados["email"] == "miguel@teste.com"
    assert dados["dois_fatores_ativo"] is False
    texto = str(dados).lower()
    assert "senha_hash" not in texto and "totp_secret" not in texto
    assert "token_hash" not in texto


def test_sprite_whitelist_e_cache_invalido(cliente, tmp_path, monkeypatch):
    # Host fora da whitelist nem é buscado (SSRF por redirect incluso).
    assert pokedex.baixar_bytes("https://169.254.169.254/latest/",
                                hosts={"raw.githubusercontent.com"}) is None
    assert pokedex._host_permitido(
        "http://raw.githubusercontent.com/x", {"raw.githubusercontent.com"}) is False
    # Cache envenenado (não é PNG) não é servido.
    monkeypatch.setattr(pokedex, "CACHE_DIR", tmp_path)
    (tmp_path / "sprites").mkdir()
    (tmp_path / "sprites" / "25.png").write_bytes(b"<html>nao e png</html>")
    monkeypatch.setattr(pokedex, "baixar_bytes", lambda *a, **k: None)
    assert pokedex.sprite_bytes(25) is None
    # CSP sandbox na rota de sprite, até no 404.
    r = cliente.get("/api/sprite/99999.png")
    assert r.headers["content-security-policy"] == "default-src 'none'; sandbox"


def test_backup_sqlite_com_integridade_e_retencao(cliente, tmp_path):
    cadastrar(cliente)
    destino = backup.fazer_backup(tmp_path / "backups", manter=2)
    assert destino.exists()
    con = sqlite3.connect(destino)
    assert con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert con.execute("SELECT COUNT(*) FROM usuarios").fetchone()[0] == 1
    backup.fazer_backup(tmp_path / "backups", manter=2)
    backup.fazer_backup(tmp_path / "backups", manter=2)
    assert len(list((tmp_path / "backups").glob("pokegg-*.sqlite3"))) == 2
