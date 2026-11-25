"""Gemeinsame Bausteine (Fixtures) für alle Tests.

Die Tests laufen gegen eine eigene Datenbank kennzeichen_test, nie gegen die
Entwicklungsdatenbank. Sie wird bei jedem Testlauf frisch angelegt und mit den
Migrationen aufgebaut; vor jedem einzelnen Test werden alle Tabellen geleert.
"""

import os
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import psycopg
import pytest
from dotenv import load_dotenv
from psycopg import sql

BACKEND = Path(__file__).resolve().parents[1]
TEST_DB = "kennzeichen_test"

load_dotenv(BACKEND.parent / ".env")


def _mit_datenbank(url: str, name: str) -> str:
    """Ersetzt in einer Adresse postgresql://.../alt den Datenbanknamen."""
    return urlunsplit(urlsplit(url)._replace(path="/" + name))


ADMIN_URL = _mit_datenbank(os.environ["DATABASE_URL"], "postgres")
TEST_URL = _mit_datenbank(os.environ["DATABASE_URL"], TEST_DB)          # als postgres
APP_TEST_URL = _mit_datenbank(os.environ["APP_DATABASE_URL"], TEST_DB)  # als app_user

# Muss passieren, BEVOR die App importiert wird: app/db.py liest die Adressen
# beim Import. load_dotenv überschreibt bereits gesetzte Variablen nicht.
os.environ["DATABASE_URL"] = TEST_URL
os.environ["APP_DATABASE_URL"] = APP_TEST_URL


@pytest.fixture(scope="session", autouse=True)
def testdatenbank():
    """Einmal pro Testlauf: Test-DB neu anlegen und alle Migrationen einspielen."""
    from alembic import command
    from alembic.config import Config

    # CREATE/DROP DATABASE geht nicht innerhalb einer Transaktion -> autocommit.
    with psycopg.connect(ADMIN_URL, autocommit=True) as conn:
        conn.execute(
            sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(TEST_DB))
        )
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(TEST_DB)))

    command.upgrade(Config(str(BACKEND / "alembic.ini")), "head")


@pytest.fixture(autouse=True)
def leere_tabellen(testdatenbank):
    """Vor jedem Test: alle Tabellen leeren, damit Tests sich nicht beeinflussen.

    Ausnahmen: alembic_version (Stand der Migrationen) und loeschgrenze (genau
    eine Zeile, die nur zurückgesetzt wird).
    """
    with psycopg.connect(TEST_URL, autocommit=True) as conn:
        tabellen = conn.execute(
            """
            SELECT string_agg(format('%I', tablename), ', ')
            FROM pg_tables
            WHERE schemaname = 'public'
              AND tablename NOT IN ('alembic_version', 'loeschgrenze')
            """
        ).fetchone()[0]
        conn.execute(f"TRUNCATE {tabellen} CASCADE")
        conn.execute("UPDATE loeschgrenze SET grenze = NULL")


@pytest.fixture(scope="session")
def client(testdatenbank):
    """Ein TestClient für den ganzen Testlauf.

    scope="session", weil der Verbindungspool nach dem Schließen nicht wieder
    geöffnet werden kann: Er wird einmal geöffnet und am Ende geschlossen.
    """
    from fastapi.testclient import TestClient

    from app import aufraeumen
    from app.main import app

    # Das tägliche Aufräumen soll während der Tests nicht von selbst laufen: Es
    # könnte mit dem Leeren der Tabellen vor jedem Test kollidieren. Die Aufräum-
    # Funktion und die Schleife haben eigene Tests (test_sync.py).
    aufraeumen.ERSTER_LAUF_NACH = 10**9

    with TestClient(app) as c:
        yield c


@pytest.fixture
def db():
    """Verbindung als postgres (umgeht RLS), um nachzusehen, was wirklich gespeichert ist."""
    with psycopg.connect(TEST_URL, autocommit=True) as conn:
        yield conn


@pytest.fixture
def app_db():
    """Verbindung als app_user, an der API vorbei: so, wie ein Angreifer mit den
    Zugangsdaten der API die Datenbank sehen würde. Ohne autocommit, damit
    set_config(..., true) bis zum Ende der Transaktion gilt."""
    with psycopg.connect(APP_TEST_URL) as conn:
        yield conn


@pytest.fixture
def registriere(client):
    """Fabrik-Fixture: registriere("Anna") legt einen Nutzer an.

    Liefert ein dict mit "id" und "header" (fertiger Authorization-Header), damit
    Tests mehrere Nutzer anlegen und als jeder von ihnen Anfragen stellen können.
    """

    def _registriere(anzeigename: str = "Testnutzer") -> dict:
        antwort = client.post("/nutzer", json={"anzeigename": anzeigename})
        assert antwort.status_code == 201, antwort.text
        daten = antwort.json()
        return {
            "id": daten["id"],
            "header": {"Authorization": f"Bearer {daten['token']}"},
        }

    return _registriere
