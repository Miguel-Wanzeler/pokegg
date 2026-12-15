"""Ambiente de teste: dev explícito (único modo com fallback de
segredo) antes de qualquer import do backend."""
import os

os.environ.setdefault("POKEGG_ENV", "development")
for _chave in ("POKEGG_TOTP_KEY", "POKEGG_BACKUP_KEY",
               "POKEGG_EMAIL_PROVIDER", "POKEGG_SMTP_PASSWORD"):
    os.environ.pop(_chave, None)
