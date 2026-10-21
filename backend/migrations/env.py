"""Alembic-Umgebung: baut die Datenbankverbindung für die Migrationen auf.

Die Adresse der Datenbank wird aus der Variable DATABASE_URL gelesen, die in der
.env im Hauptordner des Repos steht. So landen keine Zugangsdaten im Code.
"""

import os
from logging.config import fileConfig
from pathlib import Path

from alembic import context
from dotenv import load_dotenv
from sqlalchemy import create_engine, pool

# .env liegt zwei Ebenen über dieser Datei: kennzeichen-sync/.env
load_dotenv(Path(__file__).resolve().parents[2] / ".env")

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# Die Migrationen sind reines SQL; es gibt keine Python-Modelle, aus denen
# Alembic Änderungen automatisch ableiten könnte.
target_metadata = None


def datenbank_url() -> str:
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL fehlt. Wurde .env.example nach .env kopiert?")
    # SQLAlchemy braucht den Treibernamen in der Adresse: psycopg (Version 3).
    return url.replace("postgresql://", "postgresql+psycopg://", 1)


def run_migrations_offline() -> None:
    """Gibt das SQL nur aus, ohne Verbindung (alembic upgrade head --sql)."""
    context.configure(
        url=datenbank_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Verbindet sich mit der Datenbank und führt die Migrationen aus."""
    engine = create_engine(datenbank_url(), poolclass=pool.NullPool)
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
