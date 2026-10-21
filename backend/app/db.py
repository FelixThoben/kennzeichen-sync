"""Datenbankzugriff der API: Verbindungspool und Transaktionen mit Nutzerkontext."""

import os
from contextlib import contextmanager
from pathlib import Path

from dotenv import load_dotenv
from psycopg_pool import ConnectionPool

# .env liegt im Hauptordner des Repos: kennzeichen-sync/.env
load_dotenv(Path(__file__).resolve().parents[2] / ".env")

# Der Pool hält einige Verbindungen offen, statt je Anfrage eine neue aufzubauen.
# open=False: geöffnet wird erst beim Start der API (siehe lifespan in main.py).
# timeout=5: Ist keine Verbindung zu bekommen, schlägt die Anfrage nach 5 s fehl
# statt 30 s zu hängen.
pool = ConnectionPool(
    conninfo=os.environ["DATABASE_URL"],
    min_size=1,
    max_size=5,
    timeout=5,
    open=False,
)


@contextmanager
def transaktion(nutzer_id: str | None = None):
    """Öffnet eine Transaktion und setzt, falls angegeben, den Nutzerkontext.

    set_config(..., true) gilt nur bis zum Ende dieser Transaktion. Danach geht die
    Verbindung zurück in den Pool, ohne dass der Kontext an der nächsten Anfrage
    hängen bleibt. Auf app.nutzer_id bauen ab Migration 0002 die RLS-Policies auf.
    """
    # TODO (Mittwoch): Die API verbindet sich dann als eingeschränkte Rolle
    # app_user statt als postgres, damit RLS greift.
    with pool.connection() as conn:
        with conn.transaction():
            if nutzer_id is not None:
                conn.execute(
                    "SELECT set_config('app.nutzer_id', %s, true)", (nutzer_id,)
                )
            yield conn
