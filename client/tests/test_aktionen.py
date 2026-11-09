from datetime import datetime, timedelta, timezone

import pytest

from kennzeichen_client import aktionen
from kennzeichen_client.aktionen import EintragNichtGefunden, NichtAngemeldet, UngueltigeSammlung
from kennzeichen_client.kennzeichen import UngueltigesKennzeichen
from kennzeichen_client.lokale_db import LokaleDatenbank
from kennzeichen_client.modell import Sammlung
from kennzeichen_client.zuordnung import KeinePassendeSammlung

T0 = datetime(2026, 10, 1, 10, 0, tzinfo=timezone.utc)
ANNA = "00000000-0000-0000-0000-00000000000a"
BEN = "00000000-0000-0000-0000-00000000000b"


def um(minuten):
    return T0 + timedelta(minutes=minuten)


@pytest.fixture
def geraet(db):
    """Annas Gerät: angemeldet, zwei AB-Sammlungen (s1, s2) und eine CD-Sammlung (s3)."""
    db.nutzer_setzen(ANNA)
    for id_, krit, name in [("s1", "AB", "Familie"), ("s2", "AB", "Uni"), ("s3", "CD", "Arbeit")]:
        db.sammlung_speichern(Sammlung(id=id_, kriterium=krit, bezeichnung=name, erstellt_von=ANNA))
    return db


def anzahl(db, tabelle):
    return db.verbindung.execute(f"SELECT count(*) FROM {tabelle}").fetchone()[0]


# --- Erfassen ------------------------------------------------------------------

def test_erfassen_in_alle_passenden_sammlungen(geraet):
    neu = aktionen.erfassen(geraet, "d-ab 1234", um(0))

    assert {e.eintrag.sammlung_id for e in neu} == {"s1", "s2"}  # FA-07
    assert all(e.neu for e in neu)
    assert [e.kennzeichen for e in geraet.eintraege("s1")] == ["D AB 1234"]
    assert [e.kennzeichen for e in geraet.eintraege("s2")] == ["D AB 1234"]
    assert geraet.eintraege("s3") == []

    ops = geraet.ausstehende_operationen()
    assert [(o.art, o.sammlung_id, o.kennzeichen) for o in ops] == [
        ("erfassen", "s1", "D AB 1234"),
        ("erfassen", "s2", "D AB 1234"),
    ]
    assert geraet.anzahl_ausstehend() == 2                        # FA-13
    # Die op_id ist zugleich die Kennung der Erfassung
    (erfassung,) = geraet.eintraege("s1")[0].erfassungen
    assert erfassung.id == ops[0].op_id


def test_ohne_passende_sammlung_wird_nichts_gespeichert(geraet):
    with pytest.raises(KeinePassendeSammlung):                    # FA-08
        aktionen.erfassen(geraet, "K XY 1", um(0))

    assert anzahl(geraet, "eintrag") == 0
    assert geraet.anzahl_ausstehend() == 0


def test_ungueltige_eingabe_wird_nicht_gespeichert(geraet):
    with pytest.raises(UngueltigesKennzeichen):
        aktionen.erfassen(geraet, "DAB1234", um(0))

    assert geraet.anzahl_ausstehend() == 0


def test_selbst_zweimal_erfassen_aendert_nichts(geraet):
    aktionen.erfassen(geraet, "D AB 1234", um(0))
    zweites_mal = aktionen.erfassen(geraet, "D AB 1234", um(5))

    assert not any(e.neu for e in zweites_mal)                    # "schon von dir erfasst"
    (e,) = geraet.eintraege("s1")
    assert len(e.erfassungen) == 1
    assert (e.angezeigt.erfasst_am, e.angezeigt.erfasst_von) == (um(0), ANNA)
    assert geraet.anzahl_ausstehend() == 2                        # nur die ersten beiden


def test_anderer_nutzer_erfasst_dasselbe_kennzeichen(geraet):
    aktionen.erfassen(geraet, "D AB 1234", um(0))
    geraet.nutzer_setzen(BEN)                                     # z. B. Ben am selben Gerät
    aktionen.erfassen(geraet, "D AB 1234", um(5))

    (e,) = geraet.eintraege("s1")                                 # weiterhin ein Eintrag (FA-11)
    assert {f.erfasst_von for f in e.erfassungen} == {ANNA, BEN}
    assert e.angezeigt.erfasst_von == ANNA                        # früherer Zeitpunkt


def test_ohne_anmeldung_keine_aktion(db):
    with pytest.raises(NichtAngemeldet):
        aktionen.erfassen(db, "D AB 1", um(0))


# --- Löschen -------------------------------------------------------------------

def test_loeschen_wirkt_nur_in_einer_sammlung(geraet):
    aktionen.erfassen(geraet, "D AB 1234", um(0))

    aktionen.loeschen(geraet, "s1", "D AB 1234", um(10))

    assert geraet.eintraege("s1") == []                           # FA-09
    assert [e.kennzeichen for e in geraet.eintraege("s2")] == ["D AB 1234"]
    letzte = geraet.ausstehende_operationen()[-1]
    gespeichert = geraet.eintrag_lesen("s1", "D AB 1234")
    assert letzte.art == "loeschen"
    assert letzte.erfassungen == tuple(f.id for f in gespeichert.erfassungen)  # die bekannten
    assert all(f.entfernt for f in gespeichert.erfassungen)       # Löschmarker bleibt


def test_loeschen_nennt_nur_gueltige_erfassungen(geraet):
    aktionen.erfassen(geraet, "D AB 1234", um(0))
    aktionen.loeschen(geraet, "s1", "D AB 1234", um(10))
    aktionen.erfassen(geraet, "D AB 1234", um(20))
    aktionen.loeschen(geraet, "s1", "D AB 1234", um(30))

    zweite_loeschung = geraet.ausstehende_operationen()[-1]
    assert len(zweite_loeschung.erfassungen) == 1                 # nicht die schon entfernte


def test_loeschen_eines_nicht_vorhandenen_eintrags(geraet):
    with pytest.raises(EintragNichtGefunden):
        aktionen.loeschen(geraet, "s1", "D AB 1234", um(0))

    assert geraet.anzahl_ausstehend() == 0


def test_neu_erfassen_nach_loeschen(geraet):
    aktionen.erfassen(geraet, "D AB 1234", um(0))
    aktionen.loeschen(geraet, "s1", "D AB 1234", um(10))
    aktionen.erfassen(geraet, "D AB 1234", um(20))

    (e,) = geraet.eintraege("s1")
    assert (e.angezeigt.erfasst_am, e.angezeigt.erfasst_von) == (um(20), ANNA)  # K4
    assert len(e.erfassungen) == 2                                # die entfernte und die neue


# --- Sammlung anlegen ----------------------------------------------------------

def test_offline_angelegte_sammlung_ist_sofort_nutzbar(geraet):
    neu = aktionen.sammlung_anlegen(geraet, " xy ", "Urlaub", um(0))
    aktionen.erfassen(geraet, "K XY 1", um(1))

    assert neu.kriterium == "XY" and neu.erstellt_von == ANNA
    assert neu in geraet.sammlungen()
    assert [e.kennzeichen for e in geraet.eintraege(neu.id)] == ["K XY 1"]
    # Reihenfolge im Protokoll: erst die Sammlung, dann das Kennzeichen darin
    assert [o.art for o in geraet.ausstehende_operationen()] == ["sammlung_anlegen", "erfassen"]


@pytest.mark.parametrize("kriterium, bezeichnung", [("ABC", "x"), ("A1", "x"), ("", "x"), ("AB", "  ")])
def test_ungueltige_sammlung(geraet, kriterium, bezeichnung):
    with pytest.raises(UngueltigeSammlung):
        aktionen.sammlung_anlegen(geraet, kriterium, bezeichnung, um(0))

    assert geraet.anzahl_ausstehend() == 0


# --- Alles oder nichts ---------------------------------------------------------

def test_bei_fehler_mittendrin_wird_nichts_gespeichert(geraet, monkeypatch):
    """Scheitert das Protokoll bei der zweiten Sammlung, darf auch der erste
    Eintrag nicht gespeichert sein."""
    original = geraet.protokoll_anhaengen
    aufrufe = []

    def scheitert_beim_zweiten_mal(op):
        aufrufe.append(op)
        if len(aufrufe) == 2:
            raise RuntimeError("simulierter Fehler")
        original(op)

    monkeypatch.setattr(geraet, "protokoll_anhaengen", scheitert_beim_zweiten_mal)

    with pytest.raises(RuntimeError):
        aktionen.erfassen(geraet, "D AB 1234", um(0))

    assert anzahl(geraet, "eintrag") == 0
    assert anzahl(geraet, "erfassung") == 0
    assert geraet.anzahl_ausstehend() == 0


def test_alles_uebersteht_einen_neustart(tmp_path):
    pfad = tmp_path / "geraet.sqlite"
    db = LokaleDatenbank(pfad)
    db.nutzer_setzen(ANNA)
    sammlung = aktionen.sammlung_anlegen(db, "AB", "Familie", um(0))
    aktionen.erfassen(db, "D AB 1234", um(1))
    db.schliessen()

    db = LokaleDatenbank(pfad)
    assert db.nutzer_id() == ANNA
    assert [e.kennzeichen for e in db.eintraege(sammlung.id)] == ["D AB 1234"]
    assert db.anzahl_ausstehend() == 2
    db.schliessen()
