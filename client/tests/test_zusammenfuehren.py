"""Dieselben Fälle wie auf dem Server (backend/tests/test_eintraege.py), hier für
die reinen Python-Funktionen des Clients."""

import itertools
from datetime import datetime, timedelta, timezone

from kennzeichen_client.modell import Eintrag, Erfassung
from kennzeichen_client.zusammenfuehren import entfernen, hinzufuegen, vereinigen

T0 = datetime(2026, 10, 1, 10, 0, tzinfo=timezone.utc)
NUTZER = {
    "Anna": "00000000-0000-0000-0000-00000000000a",
    "Ben": "00000000-0000-0000-0000-00000000000b",
    "Clara": "00000000-0000-0000-0000-00000000000c",
}


def um(minuten):
    return T0 + timedelta(minutes=minuten)


def erfassung(id_, wer, minuten):
    return Erfassung(id_, um(minuten), NUTZER[wer])


def ausfuehren(*ops, start=None):
    """("erfassen", id, wer, minuten) oder ("loeschen", [ids]) nacheinander anwenden."""
    eintrag = start
    for op in ops:
        if op[0] == "erfassen":
            eintrag = hinzufuegen(eintrag, "s1", "D AB 1234", erfassung(*op[1:]))
        else:
            eintrag = entfernen(eintrag, op[1])
    return eintrag


def angezeigt(e):
    a = e.angezeigt
    return None if a is None else (int((a.erfasst_am - T0).total_seconds() // 60), a.erfasst_von)


# --- Konfliktfälle -------------------------------------------------------------

def test_K1_zwei_erfassungen():
    e = ausfuehren(("erfassen", "b", "Ben", 5), ("erfassen", "a", "Anna", 0))

    assert len(e.erfassungen) == 2
    assert e.sichtbar
    assert angezeigt(e) == (0, NUTZER["Anna"])  # früherer Zeitpunkt gilt (FA-11)


def test_K2_loeschen_entfernt_bekannte_erfassung():
    e = ausfuehren(("erfassen", "a", "Anna", 0), ("loeschen", ["a"]))

    assert not e.sichtbar
    assert e.erfassungen[0].entfernt  # Löschmarker bleibt


def test_K2_unbekannte_erfassung_bleibt():
    e = ausfuehren(("erfassen", "a", "Anna", 0), ("erfassen", "c", "Clara", 5), ("loeschen", ["a"]))

    assert e.sichtbar
    assert angezeigt(e) == (5, NUTZER["Clara"])


def test_K3_doppelte_loeschung_aendert_nichts():
    einmal = ausfuehren(("erfassen", "a", "Anna", 0), ("loeschen", ["a"]))

    assert entfernen(einmal, ["a"]) == einmal


def test_K4_neu_erfasst_nach_loeschung():
    """A erfasst, B löscht, C und D erfassen danach: angezeigt wird C."""
    e = ausfuehren(("erfassen", "a", "Anna", 0), ("loeschen", ["a"]),
                   ("erfassen", "c", "Clara", 20), ("erfassen", "d", "Ben", 30))

    assert angezeigt(e) == (20, NUTZER["Clara"])


def test_K6_doppelte_erfassung_aendert_nichts():
    einmal = ausfuehren(("erfassen", "a", "Anna", 0))

    assert hinzufuegen(einmal, "s1", "D AB 1234", erfassung("a", "Anna", 0)) == einmal


def test_entfernte_erfassung_wird_durch_erneutes_hinzufuegen_nicht_wiederhergestellt():
    e = ausfuehren(("erfassen", "a", "Anna", 0), ("loeschen", ["a"]), ("erfassen", "a", "Anna", 0))

    assert not e.sichtbar


def test_gleicher_zeitpunkt_kleinere_nutzer_id_wird_angezeigt():
    e = ausfuehren(("erfassen", "x", "Ben", 0), ("erfassen", "y", "Anna", 0))

    assert angezeigt(e)[1] == NUTZER["Anna"]


def test_unbekannte_kennung_entfernen_aendert_nichts():
    e = ausfuehren(("erfassen", "a", "Anna", 0))

    assert entfernen(e, ["gibt-es-nicht"]) == e


# --- Reihenfolge (NFA-08) ------------------------------------------------------

def test_reihenfolge_spielt_keine_rolle():
    """Wie auf dem Server: alle Reihenfolgen, in denen die Löschung nach der
    Erfassung kommt, die sie kennt."""
    ops = [("erfassen", "a", "Anna", 0), ("loeschen", ["a"]),
           ("erfassen", "c", "Clara", 20), ("erfassen", "d", "Ben", 30)]
    ergebnisse = set()
    for r in itertools.permutations(ops):
        if r.index(ops[0]) < r.index(ops[1]):
            ergebnisse.add(ausfuehren(*r))

    assert len(ergebnisse) == 1
    assert angezeigt(ergebnisse.pop()) == (20, NUTZER["Clara"])


# --- Vereinigen beim Abgleich --------------------------------------------------

def test_vereinigen_nimmt_alle_erfassungen_auf():
    lokal = ausfuehren(("erfassen", "a", "Anna", 0))
    server = ausfuehren(("erfassen", "b", "Ben", 5))

    assert {e.id for e in vereinigen(lokal, server).erfassungen} == {"a", "b"}


def test_vereinigen_entfernt_bleibt_entfernt():
    lokal = ausfuehren(("erfassen", "a", "Anna", 0))
    server = ausfuehren(("erfassen", "a", "Anna", 0), ("loeschen", ["a"]))

    assert not vereinigen(lokal, server).sichtbar
    assert not vereinigen(server, lokal).sichtbar


def test_vereinigen_ist_reihenfolgeunabhaengig_und_idempotent():
    a = ausfuehren(("erfassen", "a", "Anna", 0), ("erfassen", "b", "Ben", 5), ("loeschen", ["a"]))
    b = ausfuehren(("erfassen", "a", "Anna", 0), ("erfassen", "c", "Clara", 9))

    assert vereinigen(a, b) == vereinigen(b, a)
    assert vereinigen(vereinigen(a, b), b) == vereinigen(a, b)


def test_vereinigen_mit_fehlendem_eintrag():
    e = ausfuehren(("erfassen", "a", "Anna", 0))

    assert vereinigen(None, e) == e
    assert vereinigen(e, None) == e


def test_erfassungen_sind_nach_kennung_sortiert():
    e = ausfuehren(("erfassen", "z", "Anna", 0), ("erfassen", "m", "Ben", 1), ("erfassen", "a", "Clara", 2))

    assert [f.id for f in e.erfassungen] == ["a", "m", "z"]
    assert isinstance(e, Eintrag)
