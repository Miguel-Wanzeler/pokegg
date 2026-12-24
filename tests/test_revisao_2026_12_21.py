"""Correções da revisão de segurança 2026-12-21 (PokeGG, item 3):

3a. Teto global de cadastro queimável por um IP só — o limite por IP
    passa a ser checado/consumido ANTES do global.
3b. Conta criada sem provedor de e-mail (squatting/pré-sequestro) —
    confirmar o e-mail é recuperação de posse: sessões revogadas,
    senha antiga desativada, senha nova pelo link de recuperação.
"""
import sqlite3
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parent.parent / "backend"))

import auth  # noqa: E402
import email_envio  # noqa: E402
import main  # noqa: E402
import seguranca  # noqa: E402

SENHA = "senha-forte-123"
EMAIL = "miguel@teste.com"


@pytest.fixture()
def cliente(tmp_path, monkeypatch):
    monkeypatch.setenv("POKEGG_DB_PATH", str(tmp_path / "teste.sqlite3"))
    for chave in ("RAILWAY_ENVIRONMENT", "RAILWAY_PUBLIC_DOMAIN",
                  "POKEGG_TRUST_PROXY", "POKEGG_COOKIE_SECURE",
                  "POKEGG_SMTP_HOST", "POKEGG_SMTP_FROM",
                  "POKEGG_PUBLIC_URL", "POKEGG_EMAIL_PROVIDER",
                  "POKEGG_SMTP_PASSWORD", "POKEGG_RL_CADASTRO_GLOBAL"):
        monkeypatch.delenv(chave, raising=False)
    monkeypatch.setenv("POKEGG_ENV", "development")
    seguranca.limpar_janelas()
    with TestClient(main.app) as c:
        yield c
    seguranca.limpar_janelas()


def ligar_provedor(monkeypatch):
    """Provedor ligado, capturando os tokens que iriam por e-mail."""
    enviados = {}
    monkeypatch.setattr(email_envio, "configurado", lambda: True)
    monkeypatch.setattr(
        email_envio, "enviar_confirmacao",
        lambda email, token: enviados.update(confirmacao=token))
    monkeypatch.setattr(
        email_envio, "enviar_definir_senha_apos_confirmacao",
        lambda email, token: enviados.update(definir_senha=token))
    monkeypatch.setattr(
        email_envio, "enviar_recuperacao",
        lambda email, token: enviados.update(recuperacao=token))
    monkeypatch.setattr(
        email_envio, "enviar_aviso_cadastro_existente",
        lambda email: enviados.update(aviso=email))
    return enviados


# ---------- 3a: ordem dos baldes de cadastro ----------

def test_um_ip_so_nao_queima_teto_global(cliente):
    # 101 tentativas do mesmo IP: só as 10 do teto dele passam e só
    # essas 10 consomem o global (100/h). Antes, as 101 consumiam o
    # global e o cadastro legítimo abaixo tomava 429 por até 1h.
    resultados = [seguranca._permitido("203.0.113.1", "cadastro")[0]
                  for _ in range(101)]
    assert resultados.count(True) == 10
    assert resultados.count(False) == 91
    # IP novo legítimo ainda cadastra.
    assert seguranca._permitido("203.0.113.2", "cadastro")[0] is True


def test_botnet_ips_distintos_continua_barrada_pelo_global(cliente):
    # 100 IPs distintos consomem o global inteiro; o 101º IP, mesmo
    # sem ter tentado antes, é barrado pelo teto global.
    for i in range(100):
        assert seguranca._permitido(f"198.51.100.{i}", "cadastro")[0] is True
    assert seguranca._permitido("203.0.113.99", "cadastro")[0] is False


def test_fallback_memoria_mesma_ordem(cliente, monkeypatch):
    # Banco fora do ar: o fallback em memória mantém IP-antes-do-global
    # e o teto global.
    def banco_quebrado(*args):
        raise RuntimeError("banco fora")
    monkeypatch.setattr(auth, "rate_limit_permitido", banco_quebrado)
    monkeypatch.setenv("POKEGG_RL_CADASTRO_GLOBAL", "12")
    resultados = [seguranca._permitido("203.0.113.1", "cadastro")[0]
                  for _ in range(101)]
    assert resultados.count(True) == 10  # teto do IP, não do global
    # Sobraram 2 vagas do global p/ IPs novos; a 3ª barra no global.
    assert seguranca._permitido("203.0.113.2", "cadastro")[0] is True
    assert seguranca._permitido("203.0.113.3", "cadastro")[0] is True
    assert seguranca._permitido("203.0.113.4", "cadastro")[0] is False


# ---------- 3b: conta pré-provedor ----------

def test_conta_legada_confirma_e_perde_senha_antiga(cliente, monkeypatch):
    # Sem provedor: atacante (ou o dono) cadastra e entra direto.
    assert email_envio.configurado() is False
    cliente.post("/api/auth/cadastro",
                 json={"email": EMAIL, "senha": SENHA})
    assert cliente.post("/api/auth/login", json={
        "email": EMAIL, "senha": SENHA}).status_code == 200
    assert cliente.get("/api/auth/eu").status_code == 200
    assert auth.conta_por_email(EMAIL)["criada_sem_provedor"] is True

    # Provedor liga; o dono do e-mail pede o link e confirma.
    enviados = ligar_provedor(monkeypatch)
    cliente.post("/api/auth/reenviar-confirmacao", json={"email": EMAIL})
    r = cliente.post("/api/auth/confirmar-email",
                     json={"token": enviados["confirmacao"]})
    assert r.status_code == 200
    assert r.json()["precisa_nova_senha"] is True
    assert "senha antiga foi desativada" in r.json()["detail"]

    # Sessão antiga revogada e senha antiga não entra mais.
    assert cliente.get("/api/auth/eu").status_code == 401
    seguranca.limpar_rate_limit()
    assert cliente.post("/api/auth/login", json={
        "email": EMAIL, "senha": SENHA}).status_code == 401

    # Senha nova pelo link enviado ao e-mail confirmado funciona.
    r = cliente.post("/api/auth/redefinir-senha", json={
        "token": enviados["definir_senha"],
        "nova_senha": "senha-nova-do-dono-456"})
    assert r.status_code == 200
    assert cliente.post("/api/auth/login", json={
        "email": EMAIL, "senha": "senha-nova-do-dono-456"}).status_code == 200
    eu = cliente.get("/api/auth/eu").json()
    assert eu["email_confirmado"] is True
    assert auth.conta_por_email(EMAIL)["criada_sem_provedor"] is False


def test_cadastro_novo_com_provedor_confirma_e_entra_normal(
        cliente, monkeypatch):
    enviados = ligar_provedor(monkeypatch)
    cliente.post("/api/auth/cadastro",
                 json={"email": EMAIL, "senha": SENHA})
    assert auth.conta_por_email(EMAIL)["criada_sem_provedor"] is False
    r = cliente.post("/api/auth/confirmar-email",
                     json={"token": enviados["confirmacao"]})
    assert r.status_code == 200
    assert r.json()["precisa_nova_senha"] is False
    assert "definir_senha" not in enviados
    # Entra com a senha que acabou de criar, sem troca forçada.
    assert cliente.post("/api/auth/login", json={
        "email": EMAIL, "senha": SENHA}).status_code == 200


def test_migracao_marca_legada_nao_confirmada(cliente, tmp_path):
    # Banco de produção anterior a esta correção: sem a coluna.
    auth.cadastrar("legada@teste.com", SENHA, email_confirmado=False,
                   criada_sem_provedor=False)
    auth.cadastrar("confirmada@teste.com", SENHA, email_confirmado=True,
                   criada_sem_provedor=False)
    con = sqlite3.connect(tmp_path / "teste.sqlite3")
    con.execute("ALTER TABLE usuarios DROP COLUMN criada_sem_provedor")
    con.commit()
    con.close()
    auth._schema_pronto.discard(
        str((tmp_path / "teste.sqlite3").resolve()))
    # Próxima conexão roda a migração: não confirmada vira legada
    # (default seguro), confirmada não é mexida.
    assert auth.conta_por_email("legada@teste.com")[
        "criada_sem_provedor"] is True
    assert auth.conta_por_email("confirmada@teste.com")[
        "criada_sem_provedor"] is False
