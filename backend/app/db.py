"""Datenbankzugriff der API: Verbindungspool und Transaktionen mit Nutzerkontext."""

import os
from contextlib import contextmanager
from pathlib import Path
from uuid import UUID

from dotenv import load_dotenv
from psycopg_pool import ConnectionPool

# .env liegt im Hauptordner des Repos: kennzeichen-sync/.env
load_dotenv(Path(__file__).resolve().parents[2] / ".env")

# Die API verbindet sich als eingeschränkte Rolle app_user (Migration 0003),
# NICHT als postgres: Ein Superuser würde Row-Level-Security umgehen.
#
# Der Pool hält einige Verbindungen offen, statt je Anfrage eine neue aufzubauen.
# open=False: geöffnet wird erst beim Start der API (siehe lifespan in main.py).
# timeout=5: Ist keine Verbindung zu bekommen, schlägt die Anfrage nach 5 s fehl
# statt 30 s zu hängen.
pool = ConnectionPool(
    conninfo=os.environ["APP_DATABASE_URL"],
    min_size=1,
    max_size=5,
    timeout=5,
    open=False,
)


@contextmanager
def transaktion(nutzer_id: UUID | None = None):
    """Öffnet eine Transaktion und setzt, falls angegeben, den Nutzerkontext.

    set_config(..., true) gilt nur bis zum Ende dieser Transaktion. Danach geht die
    Verbindung zurück in den Pool, ohne dass der Kontext an der nächsten Anfrage
    hängen bleibt. Auf app.nutzer_id bauen die RLS-Policies (Migration 0003) auf;
    ohne nutzer_id sieht die Transaktion keine einzige Zeile.
    """
    with pool.connection() as conn:
        with conn.transaction():
            if nutzer_id is not None:
                conn.execute(
                    "SELECT set_config('app.nutzer_id', %s, true)", (str(nutzer_id),)
                )
            yield conn
