"""Backup do SQLite (contas + times) com a API de backup do SQLite.

Uso (cron/serviço agendado no Railway, mesmo volume do banco):

  POKEGG_DB_PATH=/data/pokegg.sqlite3 \
  POKEGG_BACKUP_DIR=/data/backups \
  python backend/backup.py [--manter 7]

Proteções:
- A cópia passa por VACUUM: conta/dado excluído não fica legível nas
  páginas livres do arquivo de backup (retenção de apagados é só a
  janela dos backups antigos, padrão 7 — ajuste com --manter).
- Com POKEGG_BACKUP_KEY definida (chave Fernet, gere com
  `python -c "from cryptography.fernet import Fernet;
  print(Fernet.generate_key().decode())"` e guarde FORA do servidor),
  o backup sai criptografado (.sqlite3.enc): vazar a pasta de backup
  não entrega e-mails/hashes de senha. O segredo TOTP já vai
  criptografado no próprio banco (auth.py). Sem a chave, o backup é
  texto puro protegido só por permissão 0600 — o script avisa.
- integrity_check antes de valer; mantém os N mais recentes.

Backup no MESMO volume protege de corrupção/erro humano, não de perda
do volume: copie periodicamente para fora (outro provedor) e TESTE a
restauração — backup nunca restaurado é só esperança. Restauração:
se .enc, descriptografe com `python backend/backup.py
--descriptografar pokegg-....sqlite3.enc` (mesma POKEGG_BACKUP_KEY);
pare o app, troque o arquivo do banco pelo backup (apague -wal/-shm
velhos), suba e confira /api/saude + login.
"""
import argparse
import os
import sqlite3
import sys
import time
from pathlib import Path


def _caminho_db():
    # Sem importar auth: backup não precisa do segredo de sessão.
    return Path(os.environ.get(
        "POKEGG_DB_PATH", Path(__file__).parent / "data" / "pokegg.sqlite3"))


def _fernet_backup():
    chave = os.environ.get("POKEGG_BACKUP_KEY", "").strip()
    if not chave:
        return None
    from cryptography.fernet import Fernet
    try:
        return Fernet(chave.encode())
    except (ValueError, TypeError):
        raise RuntimeError(
            "POKEGG_BACKUP_KEY inválida: gere uma chave Fernet e guarde "
            "fora do servidor (sem ela o backup criptografado não abre)")


def fazer_backup(destino_dir, manter=7):
    origem = _caminho_db()
    if not origem.exists():
        raise FileNotFoundError(f"banco não encontrado: {origem}")
    fernet = _fernet_backup()
    destino_dir = Path(destino_dir)
    destino_dir.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(destino_dir, 0o700)
    except OSError:
        pass
    carimbo = time.strftime("%Y%m%d-%H%M%S")
    destino = destino_dir / f"pokegg-{carimbo}.sqlite3"
    if destino.exists() or Path(str(destino) + ".enc").exists():
        destino = destino_dir / f"pokegg-{carimbo}-{os.getpid()}.sqlite3"
    fonte = sqlite3.connect(f"file:{origem}?mode=ro", uri=True)
    try:
        copia = sqlite3.connect(destino)
        try:
            fonte.backup(copia)
            # VACUUM reconstrói o arquivo sem as páginas livres:
            # dado excluído (conta apagada) não viaja no backup.
            copia.execute("VACUUM")
            resultado = copia.execute("PRAGMA integrity_check").fetchone()[0]
        finally:
            copia.close()
    finally:
        fonte.close()
    if resultado != "ok":
        destino.unlink(missing_ok=True)
        raise RuntimeError(f"integrity_check falhou: {resultado}")
    if fernet is not None:
        cifrado = Path(str(destino) + ".enc")
        cifrado.write_bytes(fernet.encrypt(destino.read_bytes()))
        destino.unlink()  # texto puro não fica na pasta
        destino = cifrado
    else:
        print("AVISO: POKEGG_BACKUP_KEY não definida — backup em texto "
              "puro (só permissão 0600). Defina a chave para "
              "criptografar.", file=sys.stderr)
    try:
        os.chmod(destino, 0o600)
    except OSError:
        pass
    antigos = sorted(
        list(destino_dir.glob("pokegg-*.sqlite3"))
        + list(destino_dir.glob("pokegg-*.sqlite3.enc")),
        key=lambda p: p.stat().st_mtime, reverse=True)
    for velho in antigos[max(1, manter):]:
        velho.unlink(missing_ok=True)
    return destino


def descriptografar(caminho):
    """Abre um .enc com POKEGG_BACKUP_KEY; retorna o caminho .sqlite3."""
    fernet = _fernet_backup()
    if fernet is None:
        raise RuntimeError("defina POKEGG_BACKUP_KEY para descriptografar")
    caminho = Path(caminho)
    destino = caminho.with_suffix("") if caminho.suffix == ".enc" \
        else Path(str(caminho) + ".aberto.sqlite3")
    from cryptography.fernet import InvalidToken
    try:
        dados = fernet.decrypt(caminho.read_bytes())
    except InvalidToken:
        raise RuntimeError("chave errada ou arquivo corrompido")
    destino.write_bytes(dados)
    try:
        os.chmod(destino, 0o600)
    except OSError:
        pass
    return destino


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manter", type=int, default=7,
                        help="quantos backups manter (padrão 7)")
    parser.add_argument("--descriptografar", metavar="ARQUIVO.enc",
                        help="descriptografa um backup e sai")
    args = parser.parse_args()
    if args.descriptografar:
        print(descriptografar(args.descriptografar))
        return
    destino_dir = os.environ.get("POKEGG_BACKUP_DIR", "")
    if not destino_dir:
        parser.error("defina POKEGG_BACKUP_DIR (pasta no volume persistente)")
    print(fazer_backup(destino_dir, manter=args.manter))


if __name__ == "__main__":
    main()
