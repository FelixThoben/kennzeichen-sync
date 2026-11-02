"""Einträge: Zusammenführen nach dem Konfliktkonzept (Fälle K1-K11) und Prüfungen.

Die Operationen gehen wie später beim Sync direkt an die Datenbankfunktion
eintrag_anwenden, jeweils als app_user mit Nutzerkontext und in einer eigenen
Transaktion. Gelesen wird als postgres, um den tatsächlichen Zustand zu sehen.
"""

import itertools
from datetime import datetime, timedelta, timezone

import psycopg
import pytest

from app import eintraege

T0 = datetime(2026, 10, 1, 10, 0, tzinfo=timezone.utc)  # fester Zeitpunkt in der Vergangenheit
KZ = "D AB 1234"


def um(minuten):
    return T0 + timedelta(minutes=minuten)


# --- Ausgangslage --------------------------------------------------------------

@pytest.fixture
def lage(client, registriere):
    """Sammlung "AB" von Anna, Ben ist Mitglied."""
    anna, ben = registriere("Anna"), registriere("Ben")
    sammlung = client.post(
        "/sammlungen", json={"kriterium": "AB", "bezeichnung": "AB"}, headers=anna["header"]
    ).json()["id"]
    client.post(f"/sammlungen/{sammlung}/mitglieder", json={"nutzer_id": ben["id"]}, headers=anna["header"])
    return {"sammlung": sammlung, "Anna": anna["id"], "Ben": ben["id"]}


@pytest.fixture
def op(app_db, lage):
    """op("Anna", "erfassen", 0) wendet eine Operation an, als eigene Transaktion."""

    def _op(wer, art, minuten, kennzeichen=KZ):
        app_db.execute("SELECT set_config('app.nutzer_id', %s, true)", (lage[wer],))
        anwenden = eintraege.erfassen if art == "erfassen" else eintraege.loeschen
        anwenden(app_db, lage["sammlung"], kennzeichen, um(minuten))
        app_db.commit()

    return _op


@pytest.fixture
def zustand(db, lage):
    """zustand() liest den Eintrag als postgres, also ungefiltert."""
    return lambda kennzeichen=KZ: eintraege.lesen(db, lage["sammlung"], kennzeichen)


# --- Konfliktfälle -------------------------------------------------------------

def test_K1_zwei_erfassungen_ergeben_einen_eintrag(op, zustand, lage, db):
    op("Ben", "erfassen", 5)
    op("Anna", "erfassen", 0)

    e = zustand()
    assert db.execute("SELECT count(*) FROM eintrag").fetchone()[0] == 1
    assert (e.erfasst_am, str(e.erfasst_von)) == (um(0), lage["Anna"])
    assert (e.zuletzt_erfasst_am, str(e.zuletzt_erfasst_von)) == (um(5), lage["Ben"])
    assert e.sichtbar
    assert e.angezeigt == (um(0), e.erfasst_von)  # früherer Zeitpunkt gilt (FA-11)


@pytest.mark.parametrize("loeschung_zuerst", [False, True], ids=["erfassen_zuerst", "loeschen_zuerst"])
def test_K2_spaetere_loeschung_gewinnt(op, zustand, loeschung_zuerst):
    ops = [("Anna", "erfassen", 0), ("Ben", "loeschen", 10)]
    for o in reversed(ops) if loeschung_zuerst else ops:
        op(*o)

    assert not zustand().sichtbar


@pytest.mark.parametrize("loeschung_zuerst", [False, True], ids=["erfassen_zuerst", "loeschen_zuerst"])
def test_K2_spaetere_erfassung_gewinnt(op, zustand, loeschung_zuerst):
    ops = [("Anna", "erfassen", 20), ("Ben", "loeschen", 10)]
    for o in reversed(ops) if loeschung_zuerst else ops:
        op(*o)

    assert zustand().sichtbar


def test_K2_gleichstand_erfassen_gewinnt(op, zustand):
    op("Anna", "erfassen", 10)
    op("Ben", "loeschen", 10)

    assert zustand().sichtbar


def test_K3_doppelte_loeschung_spaeterer_marker_bleibt(op, zustand):
    op("Anna", "erfassen", 0)
    op("Anna", "loeschen", 10)
    op("Ben", "loeschen", 5)

    assert zustand().geloescht_am == um(10)


def test_K4_neu_erfasst_nach_loeschung(op, zustand, lage):
    op("Anna", "erfassen", 0)
    op("Ben", "loeschen", 10)
    op("Ben", "erfassen", 20)

    e = zustand()
    assert e.sichtbar
    # Die erste Erfassung (10:00) ist durch die Löschung überholt -> die neue zählt.
    assert (e.angezeigt[0], str(e.angezeigt[1])) == (um(20), lage["Ben"])


def test_K6_doppelte_operation_aendert_nichts(op, zustand):
    op("Anna", "erfassen", 0)
    vorher = zustand()
    op("Anna", "erfassen", 0)

    assert zustand() == vorher  # einschließlich geaendert_am


def test_K11_zeitstempel_aus_der_zukunft_wird_gekappt(app_db, lage, zustand):
    app_db.execute("SELECT set_config('app.nutzer_id', %s, true)", (lage["Anna"],))
    eintraege.erfassen(app_db, lage["sammlung"], KZ, datetime.now(timezone.utc) + timedelta(days=1))
    app_db.commit()

    assert zustand().erfasst_am <= datetime.now(timezone.utc)


def test_gleicher_zeitpunkt_kleinere_nutzer_id_ist_erste_erfassung(op, zustand, lage):
    op("Anna", "erfassen", 0)
    op("Ben", "erfassen", 0)

    e = zustand()
    assert str(e.erfasst_von) == min(lage["Anna"], lage["Ben"])
    assert str(e.zuletzt_erfasst_von) == max(lage["Anna"], lage["Ben"])


def test_loeschung_vor_bekannter_erfassung(op, zustand):
    op("Ben", "loeschen", 10)
    assert zustand().erfasst_am is None and not zustand().sichtbar

    op("Anna", "erfassen", 0)
    assert not zustand().sichtbar  # Erfassung liegt vor der Löschung


# --- Reihenfolge (NFA-08) ------------------------------------------------------

def test_reihenfolge_spielt_keine_rolle(op, zustand, db):
    """Vier Operationen in allen 24 Reihenfolgen ergeben immer denselben Eintrag."""
    ops = [
        ("Anna", "erfassen", 0),
        ("Ben", "erfassen", 5),
        ("Anna", "loeschen", 10),
        ("Ben", "erfassen", 20),
    ]
    ergebnisse = set()
    for reihenfolge in itertools.permutations(ops):
        db.execute("DELETE FROM eintrag")
        for o in reihenfolge:
            op(*o)
        e = zustand()
        ergebnisse.add((e.erfasst_am, e.erfasst_von, e.zuletzt_erfasst_am,
                        e.zuletzt_erfasst_von, e.geloescht_am, e.sichtbar, e.angezeigt))

    assert len(ergebnisse) == 1
    (ergebnis,) = ergebnisse
    assert ergebnis[5] is True  # sichtbar: Bens Erfassung um 10:20 liegt nach der Löschung


# --- Prüfungen -----------------------------------------------------------------

def test_kennzeichen_muss_zur_sammlung_passen(op):
    with pytest.raises(psycopg.errors.CheckViolation, match="passt nicht zum Kriterium"):
        op("Anna", "erfassen", 0, kennzeichen="K CD 99")


def test_kennzeichen_muss_normalisiert_sein(op):
    with pytest.raises(psycopg.errors.CheckViolation):
        op("Anna", "erfassen", 0, kennzeichen="d ab 1234")


def test_kennzeichen_hoechstens_8_zeichen(op, zustand):
    op("Anna", "erfassen", 0, kennzeichen="ABC AB 12E")  # 8 Zeichen einschließlich E: erlaubt
    assert zustand("ABC AB 12E") is not None

    with pytest.raises(psycopg.errors.CheckViolation):
        op("Anna", "erfassen", 0, kennzeichen="ABC AB 123E")  # 9 Zeichen


def test_fehlermeldung_nennt_kein_kennzeichen(op):
    # NFA-06: keine Kennzeichen in Fehlermeldungen
    with pytest.raises(psycopg.errors.CheckViolation) as fehler:
        op("Anna", "erfassen", 0, kennzeichen="K CD 99")
    assert "K CD 99" not in str(fehler.value)


def test_ohne_nutzerkontext_keine_operation(app_db, lage):
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        eintraege.erfassen(app_db, lage["sammlung"], KZ, um(0))


def test_unbekannte_art_wird_abgelehnt(app_db, lage):
    app_db.execute("SELECT set_config('app.nutzer_id', %s, true)", (lage["Anna"],))
    with pytest.raises(psycopg.errors.InvalidParameterValue):
        app_db.execute("SELECT eintrag_anwenden(%s, %s, 'bearbeiten', %s)", (lage["sammlung"], KZ, um(0)))
