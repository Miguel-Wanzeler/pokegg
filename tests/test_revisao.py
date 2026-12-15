"""Correções da revisão de segurança 2026-12-15 (achados PokeGG):
trava 2FA acumulada, cadastro sem e-mail confirmado/enumeração, DoS
de trava, rate limit persistente, idle de sessão, senha forte no
reset, poke_valido completo, segredo dev, backup/TOTP e spam."""
import sqlite3
import sys
import time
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
EMAIL = "miguel@teste.com"


@pytest.fixture()
def cliente(tmp_path, monkeypatch):
    monkeypatch.setenv("POKEGG_DB_PATH", str(tmp_path / "teste.sqlite3"))
    for chave in ("RAILWAY_ENVIRONMENT", "RAILWAY_PUBLIC_DOMAIN",
                  "POKEGG_TRUST_PROXY", "POKEGG_COOKIE_SECURE",
                  "POKEGG_SMTP_HOST", "POKEGG_SMTP_FROM",
                  "POKEGG_PUBLIC_URL", "POKEGG_EMAIL_PROVIDER",
                  "POKEGG_SMTP_PASSWORD", "POKEGG_TOTP_KEY",
                  "POKEGG_BACKUP_KEY", "RENDER"):
        monkeypatch.delenv(chave, raising=False)
    monkeypatch.setenv("POKEGG_ENV", "development")
    seguranca.limpar_janelas()
    with TestClient(main.app) as c:
        yield c
    seguranca.limpar_janelas()


def cadastrar_e_logar(cliente, email=EMAIL, senha=SENHA):
    cliente.post("/api/auth/cadastro", json={"email": email, "senha": senha})
    return cliente.post("/api/auth/login",
                        json={"email": email, "senha": senha})


def codigo_errado(segredo):
    agora = int(time.time() // 30)
    validos = {auth._totp_do_contador(segredo, c)
               for c in (agora - 1, agora, agora + 1)}
    for candidato in ("000000", "111111", "222222", "333333"):
        if candidato not in validos:
            return candidato
    raise AssertionError("sem código errado disponível")


def ativar_2fa(cliente):
    inicio = cliente.post("/api/auth/2fa/iniciar", json={"senha": SENHA})
    segredo = inicio.json()["segredo"]
    codigo, _ = auth.codigo_totp(segredo)
    conf = cliente.post("/api/auth/2fa/confirmar", json={"codigo": codigo})
    assert conf.status_code == 200
    return segredo, conf.json()["codigos_recuperacao"]


def test_2fa_trava_acumulada_nao_zera_no_login(cliente, monkeypatch):
    monkeypatch.setitem(seguranca.LIMITES, "auth", (200, 300))
    cadastrar_e_logar(cliente)
    segredo, _ = ativar_2fa(cliente)
    cliente.post("/api/auth/logout")
    errado = codigo_errado(segredo)
    # Chute distribuído: 5 erros por desafio, re-login com senha certa
    # entre eles — antes isso zerava a trava; agora acumula na conta.
    for _ in range(2):
        login = cliente.post("/api/auth/login",
                             json={"email": EMAIL, "senha": SENHA})
        assert login.json()["precisa_2fa"] is True
        desafio = login.json()["desafio"]
        for _ in range(5):
            r = cliente.post("/api/auth/login/2fa",
                             json={"desafio": desafio, "codigo": errado})
            assert r.status_code == 401
    # 10 falhas acumuladas: nem o código CERTO é conferido (429).
    login = cliente.post("/api/auth/login",
                         json={"email": EMAIL, "senha": SENHA})
    assert login.json()["precisa_2fa"] is True
    codigo, _ = auth.codigo_totp(segredo)
    r = cliente.post("/api/auth/login/2fa",
                     json={"desafio": login.json()["desafio"],
                           "codigo": codigo})
    assert r.status_code == 429
    assert int(r.headers["retry-after"]) > 0
    assert cliente.get("/api/auth/eu").status_code == 401


def test_trava_senha_por_par_nao_tranca_vitima_de_outro_ip(cliente, monkeypatch):
    monkeypatch.setenv("POKEGG_TRUST_PROXY", "1")
    monkeypatch.setitem(seguranca.LIMITES, "auth", (200, 300))
    cadastrar_e_logar(cliente)
    cliente.post("/api/auth/logout")
    atacante = {"X-Real-IP": "203.0.113.66"}
    for _ in range(10):
        r = cliente.post("/api/auth/login", headers=atacante,
                         json={"email": EMAIL, "senha": "errada-12345"})
        assert r.status_code == 401
    # IP do atacante pausado para essa conta...
    r = cliente.post("/api/auth/login", headers=atacante,
                     json={"email": EMAIL, "senha": SENHA})
    assert r.status_code == 429
    # ...mas a vítima, de outro IP, entra normalmente (anti-DoS).
    r = cliente.post("/api/auth/login", headers={"X-Real-IP": "198.51.100.7"},
                     json={"email": EMAIL, "senha": SENHA})
    assert r.status_code == 200


def test_rate_limit_sensivel_persiste_no_banco(cliente, monkeypatch):
    monkeypatch.setitem(seguranca.LIMITES, "cadastro", (2, 3600))
    for i in range(2):
        r = cliente.post("/api/auth/cadastro", json={
            "email": f"u{i}@teste.com", "senha": SENHA})
        assert r.status_code == 201
    assert cliente.post("/api/auth/cadastro", json={
        "email": "u3@teste.com", "senha": SENHA}).status_code == 429
    seguranca._janelas.clear()  # simula restart (memória zera)
    assert cliente.post("/api/auth/cadastro", json={
        "email": "u4@teste.com", "senha": SENHA}).status_code == 429


def test_cadastro_teto_global_anti_spam(cliente, monkeypatch):
    monkeypatch.setenv("POKEGG_TRUST_PROXY", "1")
    monkeypatch.setenv("POKEGG_RL_CADASTRO_GLOBAL", "2")
    monkeypatch.setitem(seguranca.LIMITES, "cadastro", (100, 3600))
    for i in range(2):
        r = cliente.post("/api/auth/cadastro",
                         headers={"X-Real-IP": f"203.0.113.{i + 1}"},
                         json={"email": f"g{i}@teste.com", "senha": SENHA})
        assert r.status_code == 201
    # IP novo, mas teto global da hora estourou.
    r = cliente.post("/api/auth/cadastro",
                     headers={"X-Real-IP": "203.0.113.99"},
                     json={"email": "g3@teste.com", "senha": SENHA})
    assert r.status_code == 429


def test_sessao_idle_timeout(cliente, tmp_path):
    cadastrar_e_logar(cliente)
    assert cliente.get("/api/auth/eu").status_code == 200
    con = sqlite3.connect(tmp_path / "teste.sqlite3")
    con.execute("UPDATE sessoes SET ultimo_uso_em = ?",
                (time.time() - 47 * 3600,))
    con.commit()
    assert cliente.get("/api/auth/eu").status_code == 200  # 47h: vive
    con.execute("UPDATE sessoes SET ultimo_uso_em = ?, criado_em = ?",
                (time.time() - 49 * 3600, time.time() - 49 * 3600))
    con.commit()
    con.close()
    assert cliente.get("/api/auth/eu").status_code == 401  # 48h idle: morre


def test_senha_forte_cadastro_e_troca(cliente):
    for senha in ("curta-123",           # < 10
                  "miguel-123456",       # contém o nome do e-mail
                  "miguel@teste.com",    # igual ao e-mail
                  "senha123456",         # comum com sufixo
                  "abcdefghij",          # sequência
                  "aaaaaaaaaa"):         # repetida
        r = cliente.post("/api/auth/cadastro",
                         json={"email": EMAIL, "senha": senha})
        assert r.status_code == 422, senha
    cadastrar_e_logar(cliente)
    r = cliente.post("/api/auth/trocar-senha", json={
        "senha_atual": SENHA, "nova_senha": "miguel@teste.com"})
    assert r.status_code == 422


def test_poke_valido_completo():
    import copy
    import json
    seed = json.loads((Path(__file__).parent.parent / "backend"
                       / "data_seed" / "pokemon.json").read_text())
    bom = seed[0]
    assert pokedex.poke_valido(bom)
    for mutacao in (
            lambda p: p.pop("habilidades"),
            lambda p: p.update(extra="x"),
            lambda p: p.update(id=True),
            lambda p: p.update(id=0),
            lambda p: p.update(nome="Nome Inválido!"),
            lambda p: p.update(tipos=["grass", "grass"]),
            lambda p: p["stats"].update(hp=999),
            lambda p: p["stats"].update(hp=80.5),
            lambda p: p.update(total_stats=1),
            lambda p: p.update(habilidades=[{"nome": "x"}]),
            lambda p: p.update(sprite="https://evil.example/x.png"),
            lambda p: p.update(altura_m=-1),
            lambda p: p.update(peso_kg="muito"),
    ):
        copia = copy.deepcopy(bom)
        mutacao(copia)
        assert not pokedex.poke_valido(copia), copia
    chart = json.loads((Path(__file__).parent.parent / "backend"
                        / "data_seed" / "tipos.json").read_text())
    assert pokedex._chart_valido(chart)
    chart["fire"]["metade"].append(chart["fire"]["dobro"][0])
    assert not pokedex._chart_valido(chart)  # dobro E metade: contradição


def test_segredo_dev_so_com_ambiente_explicito(monkeypatch):
    monkeypatch.delenv("POKEGG_SESSION_SECRET", raising=False)
    monkeypatch.delenv("POKEGG_ENV", raising=False)
    with pytest.raises(RuntimeError):
        auth._segredo()  # sem env nenhuma: não é dev, recusa
    monkeypatch.setenv("POKEGG_ENV", "development")
    assert auth._segredo()  # dev explícito: fallback local
    monkeypatch.setenv("RENDER", "true")  # hospedagem fora do Railway
    with pytest.raises(RuntimeError):
        auth._segredo()  # sinal de produção vence o development
    monkeypatch.delenv("RENDER")
    monkeypatch.setenv("POKEGG_SESSION_SECRET", "curto")
    with pytest.raises(RuntimeError):
        auth._segredo()  # curto recusa sempre, até em dev


def test_totp_criptografado_no_banco_e_legado_migra(cliente, tmp_path,
                                                    monkeypatch):
    monkeypatch.setitem(seguranca.LIMITES, "auth", (100, 300))
    cadastrar_e_logar(cliente)
    segredo, _ = ativar_2fa(cliente)
    con = sqlite3.connect(tmp_path / "teste.sqlite3")
    guardado = con.execute(
        "SELECT totp_secret FROM usuarios").fetchone()[0]
    assert guardado.startswith("enc:v1:")
    assert segredo not in guardado
    assert segredo.encode() not in (tmp_path / "teste.sqlite3").read_bytes()
    # Linha antiga em texto puro: login 2FA funciona e recriptografa.
    con.execute("UPDATE usuarios SET totp_secret = ?, "
                "totp_ultimo_contador = -1", (segredo,))
    con.commit()
    con.close()
    cliente.post("/api/auth/logout")
    login = cliente.post("/api/auth/login",
                         json={"email": EMAIL, "senha": SENHA})
    codigo, _ = auth.codigo_totp(segredo)
    r = cliente.post("/api/auth/login/2fa",
                     json={"desafio": login.json()["desafio"],
                           "codigo": codigo})
    assert r.status_code == 200
    con = sqlite3.connect(tmp_path / "teste.sqlite3")
    assert con.execute("SELECT totp_secret FROM usuarios"
                       ).fetchone()[0].startswith("enc:v1:")
    con.close()


def test_backup_criptografado_e_sem_apagados(cliente, tmp_path, monkeypatch):
    from cryptography.fernet import Fernet
    cadastrar_e_logar(cliente)
    # Conta criada e excluída: o e-mail dela não pode viajar no backup.
    marcador = "apagada-marcador@teste.com"
    uid = auth.cadastrar(marcador, SENHA, email_confirmado=False)
    auth.excluir_conta(uid)
    destino = backup.fazer_backup(tmp_path / "backups", manter=7)
    assert marcador.encode() not in destino.read_bytes()
    # Com chave: sai .enc, texto puro some, descriptografa de volta.
    monkeypatch.setenv("POKEGG_BACKUP_KEY", Fernet.generate_key().decode())
    cifrado = backup.fazer_backup(tmp_path / "backups", manter=7)
    assert cifrado.suffix == ".enc"
    assert not list((tmp_path / "backups").glob("pokegg-*.sqlite3")) \
        or destino.exists()  # o antigo em claro pode restar na retenção
    assert EMAIL.encode() not in cifrado.read_bytes()
    aberto = backup.descriptografar(cifrado)
    con = sqlite3.connect(aberto)
    assert con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert con.execute("SELECT COUNT(*) FROM usuarios").fetchone()[0] == 1
    con.close()
    monkeypatch.setenv("POKEGG_BACKUP_KEY", Fernet.generate_key().decode())
    with pytest.raises(RuntimeError):
        backup.descriptografar(cifrado)  # chave errada não abre


def test_spam_honeypot_e_email_descartavel(cliente):
    r = cliente.post("/api/auth/cadastro", json={
        "email": "robo@teste.com", "senha": SENHA,
        "website": "https://spam.example"})
    assert r.status_code == 201  # resposta genérica igual
    # ...mas conta nenhuma foi criada.
    assert cliente.post("/api/auth/login", json={
        "email": "robo@teste.com", "senha": SENHA}).status_code == 401
    r = cliente.post("/api/auth/cadastro", json={
        "email": "alguem@mailinator.com", "senha": SENHA})
    assert r.status_code == 422


def test_preset_provedor_gratuito_via_env(monkeypatch):
    monkeypatch.setenv("POKEGG_EMAIL_PROVIDER", "resend")
    monkeypatch.setenv("POKEGG_PUBLIC_URL", "https://pokegg.example")
    monkeypatch.setenv("POKEGG_SMTP_FROM", "PokeGG <conta@dominio.example>")
    monkeypatch.delenv("POKEGG_SMTP_PASSWORD", raising=False)
    assert email_envio.configurado() is False  # sem chave: não simula
    monkeypatch.setenv("POKEGG_SMTP_PASSWORD", "re_chave-de-teste")
    cfg = email_envio._config()
    assert cfg["host"] == "smtp.resend.com" and cfg["usuario"] == "resend"
    monkeypatch.setenv("POKEGG_EMAIL_PROVIDER", "brevo")
    monkeypatch.setenv("POKEGG_SMTP_USER", "conta@dominio.example")
    cfg = email_envio._config()
    assert cfg["host"] == "smtp-relay.brevo.com"


def test_purga_nao_confirmadas_antigas(cliente, tmp_path):
    velha = auth.cadastrar("velha@teste.com", SENHA, email_confirmado=False)
    confirmada = auth.cadastrar("ok@teste.com", SENHA, email_confirmado=True)
    con = sqlite3.connect(tmp_path / "teste.sqlite3")
    con.execute("UPDATE usuarios SET criado_em = ?",
                (time.time() - 8 * 86400,))
    con.commit()
    con.close()
    assert auth.purgar_contas_nao_confirmadas() == 1
    assert auth.conta_por_email("velha@teste.com") is None
    assert auth.conta_por_email("ok@teste.com")["id"] == confirmada
    assert velha != confirmada


def test_trocar_senha_logado_nao_zera_trava_2fa(cliente, monkeypatch):
    monkeypatch.setitem(seguranca.LIMITES, "auth", (200, 300))
    cadastrar_e_logar(cliente)
    segredo, _ = ativar_2fa(cliente)
    errado = codigo_errado(segredo)
    for _ in range(10):
        r = cliente.post("/api/auth/2fa/desativar",
                         json={"senha": SENHA, "codigo": errado})
        assert r.status_code == 401
    # Trava cheia; trocar a senha logado NÃO destrava o chute.
    r = cliente.post("/api/auth/trocar-senha", json={
        "senha_atual": SENHA, "nova_senha": "outra-senha-456"})
    assert r.status_code == 200
    codigo, _ = auth.codigo_totp(segredo)
    r = cliente.post("/api/auth/2fa/desativar",
                     json={"senha": "outra-senha-456", "codigo": codigo})
    assert r.status_code == 429
