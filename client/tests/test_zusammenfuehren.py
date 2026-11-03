"""Dieselben Fälle wie auf dem Server (backend/tests/test_eintraege.py), hier für
die reine Python-Funktion des Clients."""

import itertools
from datetime import datetime, timedelta, timezone

import pytest

from kennzeichen_client.zusammenfuehren import anwenden

T0 = datetime(2026, 10, 1, 10, 0, tzinfo=timezone.utc)
ANNA = "00000000-0000-0000-0000-00000000000a"
BEN = "00000000-0000-0000-0000-00000000000b"
NUTZER = {"Anna": ANNA, "Ben": BEN}


def um(minuten):
    return T0 + timedelta(minutes=minuten)


def ausfuehren(*ops, start=None):
    """Wendet Operationen (wer, art, minuten) nacheinander an."""
    eintrag = start
    for wer, art, minuten in ops:
        eintrag = anwenden(eintrag, "s1", "D AB 1234", art, um(minuten), NUTZER[wer])
    return eintrag


def test_K1_zwei_erfassungen():
    e = ausfuehren(("Ben", "erfassen", 5), ("Anna", "erfassen", 0))

    assert (e.erfasst_am, e.erfasst_von) == (um(0), ANNA)
    assert (e.zuletzt_erfasst_am, e.zuletzt_erfasst_von) == (um(5), BEN)
    assert e.angezeigt == (um(0), ANNA)


@pytest.mark.parametrize("umgekehrt", [False, True])
def test_K2_spaetere_loeschung_gewinnt(umgekehrt):
    ops = [("Anna", "erfassen", 0), ("Ben", "loeschen", 10)]
    assert not ausfuehren(*(reversed(ops) if umgekehrt else ops)).sichtbar


@pytest.mark.parametrize("umgekehrt", [False, True])
def test_K2_spaetere_erfassung_gewinnt(umgekehrt):
    ops = [("Anna", "erfassen", 20), ("Ben", "loeschen", 10)]
    assert ausfuehren(*(reversed(ops) if umgekehrt else ops)).sichtbar


def test_K2_gleichstand_erfassen_gewinnt():
    assert ausfuehren(("Anna", "erfassen", 10), ("Ben", "loeschen", 10)).sichtbar


def test_K3_spaeterer_loeschmarker_bleibt():
    e = ausfuehren(("Anna", "erfassen", 0), ("Anna", "loeschen", 10), ("Ben", "loeschen", 5))
    assert e.geloescht_am == um(10)


def test_K4_neu_erfasst_nach_loeschung():
    e = ausfuehren(("Anna", "erfassen", 0), ("Ben", "loeschen", 10), ("Ben", "erfassen", 20))
    assert e.angezeigt == (um(20), BEN)


def test_K6_doppelte_operation_aendert_nichts():
    einmal = ausfuehren(("Anna", "erfassen", 0))
    assert ausfuehren(("Anna", "erfassen", 0), start=einmal) == einmal


def test_gleicher_zeitpunkt_kleinere_id_ist_erste_erfassung():
    e = ausfuehren(("Ben", "erfassen", 0), ("Anna", "erfassen", 0))
    assert (e.erfasst_von, e.zuletzt_erfasst_von) == (ANNA, BEN)


def test_loeschung_vor_erfassung():
    nur_geloescht = ausfuehren(("Ben", "loeschen", 10))
    assert nur_geloescht.erfasst_am is None and not nur_geloescht.sichtbar
    assert not ausfuehren(("Anna", "erfassen", 0), start=nur_geloescht).sichtbar


def test_reihenfolge_spielt_keine_rolle():
    ops = [("Anna", "erfassen", 0), ("Ben", "erfassen", 5), ("Anna", "loeschen", 10), ("Ben", "erfassen", 20)]
    ergebnisse = {ausfuehren(*r) for r in itertools.permutations(ops)}

    assert len(ergebnisse) == 1  # alle 24 Reihenfolgen -> derselbe Eintrag
    assert next(iter(ergebnisse)).angezeigt == (um(20), BEN)


def test_unbekannte_art():
    with pytest.raises(ValueError):
        anwenden(None, "s1", "D AB 1", "bearbeiten", um(0), ANNA)
