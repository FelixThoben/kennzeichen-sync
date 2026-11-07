"""Grundlagen der Zugriffstrennung in der Datenbank (Migration 0003).

Diese Tests gehen an der API vorbei direkt als app_user auf die Datenbank.
Die ausführlichen Negativtests (Angriffe) folgen am Donnerstag.
"""

import psycopg
import pytest


def als(conn, nutzer):
    """Setzt den Nutzerkontext für die laufende Transaktion, wie es die API tut."""
    conn.execute("SELECT set_config('app.nutzer_id', %s, true)", (nutzer["id"],))


@pytest.fixture
def annas_sammlung(client, registriere):
    anna = registriere("Anna")
    antwort = client.post(
        "/sammlungen", json={"kriterium": "AB", "bezeichnung": "Annas AB"}, headers=anna["header"]
    )
    return anna, antwort.json()["id"]


def test_app_user_ist_eingeschraenkt(app_db):
    rolle = app_db.execute(
        "SELECT current_user, rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user"
    ).fetchone()

    assert rolle == ("app_user", False, False)


def test_ohne_nutzerkontext_ist_nichts_sichtbar(app_db, annas_sammlung):
    # Fail-closed: Vergisst die API den Kontext, sieht sie nichts statt alles.
    for tabelle in ["nutzer", "sammlung", "mitgliedschaft", "eintrag", "erfassung"]:
        anzahl = app_db.execute(f"SELECT count(*) FROM {tabelle}").fetchone()[0]
        assert anzahl == 0, tabelle


def test_mit_nutzerkontext_nur_eigene_sammlungen(app_db, registriere, annas_sammlung):
    anna, sammlung_id = annas_sammlung
    ben = registriere("Ben")

    als(app_db, ben)
    bei_ben = app_db.execute("SELECT count(*) FROM sammlung").fetchone()[0]
    app_db.rollback()

    als(app_db, anna)
    bei_anna = app_db.execute("SELECT id::text FROM sammlung").fetchall()

    assert bei_ben == 0
    assert bei_anna == [(sammlung_id,)]


def test_app_user_kann_zugang_nicht_lesen(app_db):
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        app_db.execute("SELECT * FROM zugang")


def test_app_user_kann_keine_nutzer_direkt_anlegen(app_db):
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        app_db.execute("INSERT INTO nutzer (anzeigename) VALUES ('Mallory')")
