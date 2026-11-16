import sqlite3
from datetime import datetime, timezone

import pytest

from kennzeichen_client.lokale_db import LokaleDatenbank
from kennzeichen_client.modell import Eintrag, Erfassung, Mitglied, Operation, Sammlung

ANNA = "00000000-0000-0000-0000-00000000000a"


def sammlung(id_, kriterium="AB", bezeichnung="Test"):
    return Sammlung(id=id_, kriterium=kriterium, bezeichnung=bezeichnung, erstellt_von=ANNA)


T0 = datetime(2026, 10, 1, 10, 0, tzinfo=timezone.utc)


def test_sechs_tabellen_werden_angelegt(db):
    tabellen = {
        z[0] for z in db.verbindung.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
        )
    }
    assert tabellen == {"sammlung", "eintrag", "erfassung", "mitglied", "aenderungsprotokoll", "abgleich"}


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
    db.eintrag_schreiben(Eintrag("s1", "D AB 1", (Erfassung("e1", T0, ANNA),)))

    db.sammlung_entfernen("s1")

    assert db.verbindung.execute("SELECT count(*) FROM eintrag").fetchone()[0] == 0
    assert db.verbindung.execute("SELECT count(*) FROM erfassung").fetchone()[0] == 0


def test_eintrag_schreiben_und_lesen(db):
    db.sammlung_speichern(sammlung("s1"))
    e = Eintrag("s1", "D AB 1", (Erfassung("e1", T0, ANNA), Erfassung("e2", T0, "b", entfernt=True)))

    db.eintrag_schreiben(e)

    assert db.eintrag_lesen("s1", "D AB 1") == e
    assert db.eintrag_lesen("s1", "D AB 2") is None


def test_entfernt_wird_nie_zurueckgesetzt(db):
    db.sammlung_speichern(sammlung("s1"))
    db.eintrag_schreiben(Eintrag("s1", "D AB 1", (Erfassung("e1", T0, ANNA, entfernt=True),)))

    db.eintrag_schreiben(Eintrag("s1", "D AB 1", (Erfassung("e1", T0, ANNA),)))  # älterer Stand

    assert db.eintrag_lesen("s1", "D AB 1").erfassungen[0].entfernt


def test_unsichtbare_eintraege_fehlen_in_der_liste(db):
    db.sammlung_speichern(sammlung("s1"))
    db.eintrag_schreiben(Eintrag("s1", "D AB 1", (Erfassung("e1", T0, ANNA),)))
    db.eintrag_schreiben(Eintrag("s1", "D AB 2", (Erfassung("e2", T0, ANNA, entfernt=True),)))

    assert [e.kennzeichen for e in db.eintraege("s1")] == ["D AB 1"]


def test_protokoll_speichert_kennungen_einer_loeschung(db):
    db.protokoll_anhaengen(Operation("op1", "loeschen", "s1", T0, kennzeichen="D AB 1", erfassungen=("e1", "e2")))
    db.protokoll_anhaengen(Operation("op2", "erfassen", "s1", T0, kennzeichen="D AB 2"))

    loeschen, erfassen = db.ausstehende_operationen()
    assert loeschen.erfassungen == ("e1", "e2")
    assert erfassen.erfassungen is None


def test_datei_im_alten_format_wird_neu_angelegt(tmp_path):
    pfad = tmp_path / "alt.sqlite"
    alt = sqlite3.connect(pfad)
    alt.executescript(
        """
        CREATE TABLE eintrag (sammlung_id TEXT, kennzeichen TEXT, erfasst_am TEXT, geloescht_am TEXT);
        INSERT INTO eintrag VALUES ('s1', 'D AB 1', '2026-10-01', NULL);
        PRAGMA user_version = 2;
        """
    )
    alt.close()

    db = LokaleDatenbank(pfad)

    spalten = {z[1] for z in db.verbindung.execute("PRAGMA table_info(eintrag)")}
    assert spalten == {"sammlung_id", "kennzeichen"}
    assert db.verbindung.execute("PRAGMA user_version").fetchone()[0] == 3
    db.schliessen()


def test_anmeldung_wird_gespeichert(db):
    db.anmelden("http://192.168.0.2:8000", ANNA, "geheim")
    db.server_url_setzen("http://192.168.0.3:8000")             # IP hat sich geändert

    assert (db.server_url(), db.nutzer_id(), db.token()) == ("http://192.168.0.3:8000", ANNA, "geheim")


def test_mitglieder_werden_ersetzt_und_mit_der_sammlung_entfernt(db):
    db.sammlung_speichern(sammlung("s1"))
    db.mitglieder_speichern("s1", [Mitglied("b", "Ben"), Mitglied(ANNA, "Anna", True)])
    db.mitglieder_speichern("s1", [Mitglied(ANNA, "Anna", True), Mitglied("c", "Clara")])

    assert db.mitglieder("s1") == [Mitglied(ANNA, "Anna", True), Mitglied("c", "Clara")]
    assert db.namen() == {ANNA: "Anna", "c": "Clara"}
    db.sammlung_entfernen("s1")
    assert db.namen() == {}


def test_protokoll_einer_sammlung_verwerfen(db):
    db.protokoll_anhaengen(Operation("op1", "erfassen", "s1", T0, kennzeichen="D AB 1"))
    db.protokoll_anhaengen(Operation("op2", "erfassen", "s2", T0, kennzeichen="D CD 1"))

    db.protokoll_entfernen_fuer_sammlung("s1")

    assert [o.op_id for o in db.ausstehende_operationen()] == ["op2"]
