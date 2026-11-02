import sqlite3

import pytest

from kennzeichen_client.lokale_db import LokaleDatenbank
from kennzeichen_client.modell import Sammlung

ANNA = "00000000-0000-0000-0000-00000000000a"


def sammlung(id_, kriterium="AB", bezeichnung="Test"):
    return Sammlung(id=id_, kriterium=kriterium, bezeichnung=bezeichnung, erstellt_von=ANNA)


def test_vier_tabellen_werden_angelegt(db):
    tabellen = {
        z[0] for z in db.verbindung.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
        )
    }
    assert tabellen == {"sammlung", "eintrag", "aenderungsprotokoll", "abgleich"}


def test_daten_ueberstehen_neues_oeffnen(tmp_path):
    pfad = tmp_path / "geraet.sqlite"
    erste = LokaleDatenbank(pfad)
    erste.sammlung_speichern(sammlung("s1"))
    erste.schliessen()

    zweite = LokaleDatenbank(pfad)  # Schema anlegen ist gefahrlos wiederholbar
    assert zweite.sammlungen() == [sammlung("s1")]
    zweite.schliessen()


def test_abgleich_hat_genau_eine_zeile(tmp_path):
    pfad = tmp_path / "geraet.sqlite"
    LokaleDatenbank(pfad).schliessen()
    db = LokaleDatenbank(pfad)

    assert db.verbindung.execute("SELECT count(*) FROM abgleich").fetchone()[0] == 1
    db.schliessen()


def test_sammlung_speichern_aktualisiert_bestehende(db):
    db.sammlung_speichern(sammlung("s1", bezeichnung="alt"))
    db.sammlung_speichern(sammlung("s1", bezeichnung="neu"))

    assert db.sammlungen() == [sammlung("s1", bezeichnung="neu")]


def test_fremdschluessel_werden_geprueft(db):
    with pytest.raises(sqlite3.IntegrityError):
        with db.verbindung:
            db.verbindung.execute(
                "INSERT INTO eintrag (sammlung_id, kennzeichen) VALUES ('gibt-es-nicht', 'D AB 1')"
            )


def test_sammlung_entfernen_loescht_ihre_eintraege(db):
    db.sammlung_speichern(sammlung("s1"))
    with db.verbindung:
        db.verbindung.execute("INSERT INTO eintrag (sammlung_id, kennzeichen) VALUES ('s1', 'D AB 1')")

    db.sammlung_entfernen("s1")

    assert db.verbindung.execute("SELECT count(*) FROM eintrag").fetchone()[0] == 0
