"""Backup do SQLite (contas + times) com a API de backup do SQLite.

Uso (cron/serviço agendado no Railway, mesmo volume do banco):

  POKEGG_DB_PATH=/data/pokegg.sqlite3 \
  POKEGG_BACKUP_DIR=/data/backups \
  python backend/backup.py [--manter 14]

Cópia consistente mesmo com o app escrevendo (WAL), conferida com
PRAGMA integrity_check antes de valer; mantém os N mais recentes.
Backup no MESMO volume protege de corrupção/erro humano, não de perda
do volume: copie periodicamente para fora (outro provedor) e TESTE a
restauração — backup nunca restaurado é só esperança. Restauração:
pare o app, troque o arquivo do banco pelo backup (apague -wal/-shm
velhos), suba e confira /api/saude + login.
"""
import argparse
import os
import sqlite3
import time
from pathlib import Path

def _caminho_db():
    # Sem importar auth: backup não precisa do segredo de sessão.
    return Path(os.environ.get(
        "POKEGG_DB_PATH", Path(__file__).parent / "data" / "pokegg.sqlite3"))


def fazer_backup(destino_dir, manter=14):
    origem = _caminho_db()
    if not origem.exists():
        raise FileNotFoundError(f"banco não encontrado: {origem}")
    destino_dir = Path(destino_dir)
    destino_dir.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(destino_dir, 0o700)
    except OSError:
        pass
    carimbo = time.strftime("%Y%m%d-%H%M%S")
    destino = destino_dir / f"pokegg-{carimbo}.sqlite3"
    if destino.exists():  # dois backups no mesmo segundo
        destino = destino_dir / f"pokegg-{carimbo}-{os.getpid()}.sqlite3"
    fonte = sqlite3.connect(f"file:{origem}?mode=ro", uri=True)
    try:
        copia = sqlite3.connect(destino)
        try:
            fonte.backup(copia)
            resultado = copia.execute("PRAGMA integrity_check").fetchone()[0]
        finally:
            copia.close()
    finally:
        fonte.close()
    if resultado != "ok":
        destino.unlink(missing_ok=True)
        raise RuntimeError(f"integrity_check falhou: {resultado}")
    try:
        os.chmod(destino, 0o600)
    except OSError:
        pass
    antigos = sorted(destino_dir.glob("pokegg-*.sqlite3"),
                     key=lambda p: p.stat().st_mtime, reverse=True)
    for velho in antigos[max(1, manter):]:
        velho.unlink(missing_ok=True)
    return destino


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manter", type=int, default=14,
                        help="quantos backups manter (padrão 14)")
    args = parser.parse_args()
    destino_dir = os.environ.get("POKEGG_BACKUP_DIR", "")
    if not destino_dir:
        parser.error("defina POKEGG_BACKUP_DIR (pasta no volume persistente)")
    print(fazer_backup(destino_dir, manter=args.manter))


if __name__ == "__main__":
    main()
