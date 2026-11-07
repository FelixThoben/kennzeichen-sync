"""Einträge: Zusammenführen nach dem Konfliktkonzept und Prüfungen (Migration 0007).

Ein Eintrag besteht aus Erfassungen mit eigener Kennung. Löschen entfernt die
Erfassungen, die der Löschende kannte (OR-Set). Die Operationen gehen wie später
beim Sync direkt an die Datenbankfunktionen, jeweils als app_user mit
Nutzerkontext und in einer eigenen Transaktion. Gelesen wird als postgres, um
den tatsächlichen Zustand zu sehen.
"""

import itertools
import uuid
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
    """Sammlung "AB" von Anna, Ben und Clara sind Mitglieder."""
    anna, ben, clara = registriere("Anna"), registriere("Ben"), registriere("Clara")
    sammlung = client.post(
        "/sammlungen", json={"kriterium": "AB", "bezeichnung": "AB"}, headers=anna["header"]
    ).json()["id"]
    for wer in (ben, clara):
        client.post(f"/sammlungen/{sammlung}/mitglieder", json={"nutzer_id": wer["id"]}, headers=anna["header"])
    return {"sammlung": sammlung, "Anna": anna["id"], "Ben": ben["id"], "Clara": clara["id"]}


@pytest.fixture
def als(app_db, lage):
    """als("Anna") setzt den Nutzerkontext für die laufende Transaktion."""
    return lambda wer: app_db.execute("SELECT set_config('app.nutzer_id', %s, true)", (lage[wer],))


@pytest.fixture
def erfasse(app_db, als, lage):
    """erfasse("Anna", 0) fügt eine Erfassung hinzu und liefert ihre Kennung."""

    def _erfasse(wer, minuten, kennzeichen=KZ, id=None):
        id = id or uuid.uuid4()
        als(wer)
        eintraege.erfassen(app_db, id, lage["sammlung"], kennzeichen, um(minuten))
        app_db.commit()
        return id

    return _erfasse


@pytest.fixture
def loesche(app_db, als, lage):
    """loesche("Ben", [a]) entfernt die Erfassungen, die Ben kannte."""

    def _loesche(wer, ids, kennzeichen=KZ):
        als(wer)
        eintraege.entfernen(app_db, lage["sammlung"], kennzeichen, ids)
        app_db.commit()

    return _loesche


@pytest.fixture
def zustand(db, lage):
    """zustand() liest den Eintrag als postgres, also ungefiltert."""
    return lambda kennzeichen=KZ: eintraege.lesen(db, lage["sammlung"], kennzeichen)


def angezeigt(e):
    """(Minuten, Nutzer-ID) der angezeigten Erfassung, zum bequemen Vergleichen."""
    a = e.angezeigt
    return None if a is None else (int((a.erfasst_am - T0).total_seconds() // 60), str(a.erfasst_von))


# --- Konfliktfälle -------------------------------------------------------------

def test_K1_zwei_erfassungen_ergeben_einen_eintrag(erfasse, zustand, lage, db):
    erfasse("Ben", 5)
    erfasse("Anna", 0)

    e = zustand()
    assert db.execute("SELECT count(*) FROM eintrag").fetchone()[0] == 1
    assert len(e.erfassungen) == 2
    assert e.sichtbar
    assert angezeigt(e) == (0, lage["Anna"])  # früherer Zeitpunkt gilt (FA-11)


def test_K2_loeschen_entfernt_bekannte_erfassung(erfasse, loesche, zustand):
    a = erfasse("Anna", 0)
    loesche("Ben", [a])

    assert not zustand().sichtbar


def test_K2_unbekannte_erfassung_bleibt(erfasse, loesche, zustand, lage):
    """Ben löscht, was er kannte (a). Clara hat das Auto unabhängig davon gesehen
    (c), ohne von der Löschung zu wissen. c bleibt bestehen."""
    a = erfasse("Anna", 0)
    erfasse("Clara", 5)
    loesche("Ben", [a])

    e = zustand()
    assert e.sichtbar
    assert angezeigt(e) == (5, lage["Clara"])


def test_K2_loeschen_entfernt_alle_bekannten(erfasse, loesche, zustand):
    a = erfasse("Anna", 0)
    c = erfasse("Clara", 5)
    loesche("Ben", [a, c])  # Ben kannte beide

    assert not zustand().sichtbar


def test_K3_doppelte_loeschung_aendert_nichts(erfasse, loesche, zustand, db):
    a = erfasse("Anna", 0)
    loesche("Anna", [a])
    vorher = db.execute("SELECT entfernt_am FROM erfassung").fetchone()[0]
    geaendert = zustand().geaendert_am

    loesche("Ben", [a])

    assert db.execute("SELECT entfernt_am FROM erfassung").fetchone()[0] == vorher
    assert zustand().geaendert_am == geaendert


def test_K4_neu_erfasst_nach_loeschung(erfasse, loesche, zustand, lage):
    """A erfasst, B löscht, C und D erfassen danach. Angezeigt wird C, die
    früheste Erfassung nach der Löschung (vorher: D)."""
    a = erfasse("Anna", 0)
    loesche("Ben", [a])
    erfasse("Clara", 20)
    erfasse("Ben", 30)

    e = zustand()
    assert e.sichtbar
    assert angezeigt(e) == (20, lage["Clara"])


def test_K6_doppelte_erfassung_aendert_nichts(erfasse, zustand):
    a = erfasse("Anna", 0)
    vorher = zustand()
    erfasse("Anna", 0, id=a)  # dieselbe Operation noch einmal

    assert zustand() == vorher  # einschließlich geaendert_am


def test_K11_zeitstempel_aus_der_zukunft_wird_gekappt(app_db, als, lage, zustand):
    als("Anna")
    eintraege.erfassen(app_db, uuid.uuid4(), lage["sammlung"], KZ, datetime.now(timezone.utc) + timedelta(days=1))
    app_db.commit()

    assert zustand().erfassungen[0].erfasst_am <= datetime.now(timezone.utc)


def test_gleicher_zeitpunkt_kleinere_nutzer_id_wird_angezeigt(erfasse, zustand, lage):
    erfasse("Anna", 0)
    erfasse("Ben", 0)

    assert angezeigt(zustand())[1] == min(lage["Anna"], lage["Ben"])


def test_unbekannte_kennung_entfernen_aendert_nichts(erfasse, loesche, zustand):
    erfasse("Anna", 0)
    vorher = zustand()
    loesche("Ben", [uuid.uuid4()])

    assert zustand() == vorher


def test_entfernt_am_ist_serverzeit(erfasse, loesche, db):
    a = erfasse("Anna", 0)  # Erfassungszeitpunkt liegt in der Vergangenheit
    loesche("Ben", [a])

    entfernt_am = db.execute("SELECT entfernt_am FROM erfassung").fetchone()[0]
    assert abs(entfernt_am - datetime.now(timezone.utc)) < timedelta(seconds=5)


def test_mehrere_nutzer_erfassen_dasselbe_kennzeichen(erfasse, zustand, lage):
    erfasse("Anna", 0)
    erfasse("Ben", 5)
    erfasse("Clara", 10)

    gesehen_von = {str(e.erfasst_von) for e in zustand().gueltige}
    assert gesehen_von == {lage["Anna"], lage["Ben"], lage["Clara"]}


def test_derselbe_nutzer_nur_einmal(erfasse):
    erfasse("Anna", 0)

    with pytest.raises(psycopg.errors.UniqueViolation, match="erfassung_einmal_je_nutzer"):
        erfasse("Anna", 5)  # z. B. offline auf einem zweiten Gerät


def test_nach_loeschung_darf_derselbe_nutzer_erneut_erfassen(erfasse, loesche, zustand, lage):
    a = erfasse("Anna", 0)
    loesche("Ben", [a])
    erfasse("Anna", 20)

    e = zustand()
    assert e.sichtbar
    assert angezeigt(e) == (20, lage["Anna"])


def test_kennung_einer_fremden_erfassung_ist_vergeben(erfasse):
    a = erfasse("Anna", 0)

    with pytest.raises(psycopg.errors.UniqueViolation):
        erfasse("Ben", 0, id=a)  # gleiche Kennung, aber nicht Bens Erfassung


# --- Reihenfolge (NFA-08) ------------------------------------------------------

def reihenfolgen(ops, vorher):
    """Alle Reihenfolgen, in denen jede Löschung nach den Erfassungen kommt, die sie
    kennt. Eine andere Reihenfolge kann es nicht geben: Kennungen lernt ein Gerät
    nur über den Server oder von sich selbst, also erst nach der Erfassung."""
    for r in itertools.permutations(ops):
        if all(r.index(a) < r.index(b) for a, b in vorher):
            yield r


@pytest.mark.parametrize("fall", ["zwei_bleiben", "d_statt_c"])
def test_reihenfolge_spielt_keine_rolle(fall, erfasse, loesche, zustand, db, lage):
    a, b, c = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    if fall == "zwei_bleiben":
        ops = [("erfassen", "Anna", 0, a), ("erfassen", "Ben", 5, b),
               ("loeschen", "Anna", [a]), ("erfassen", "Clara", 20, c)]
        erwartet = (5, lage["Ben"])  # Anna kannte nur a; b und c bleiben
    else:
        ops = [("erfassen", "Anna", 0, a), ("loeschen", "Ben", [a]),
               ("erfassen", "Clara", 20, b), ("erfassen", "Ben", 30, c)]
        erwartet = (20, lage["Clara"])
    loeschung = next(o for o in ops if o[0] == "loeschen")
    erfassung_a = ops[0]

    ergebnisse = set()
    anzahl = 0
    for r in reihenfolgen(ops, vorher=[(erfassung_a, loeschung)]):
        db.execute("DELETE FROM eintrag")
        for o in r:
            if o[0] == "erfassen":
                erfasse(o[1], o[2], id=o[3])
            else:
                loesche(o[1], o[2])
        e = zustand()
        ergebnisse.add((frozenset((x.id, x.entfernt) for x in e.erfassungen), angezeigt(e)))
        anzahl += 1

    assert anzahl == 12
    assert len(ergebnisse) == 1
    assert next(iter(ergebnisse))[1] == erwartet


# --- Prüfungen -----------------------------------------------------------------

def test_kennzeichen_muss_zur_sammlung_passen(erfasse):
    with pytest.raises(psycopg.errors.CheckViolation, match="passt nicht zum Kriterium"):
        erfasse("Anna", 0, kennzeichen="K CD 99")


def test_kennzeichen_muss_normalisiert_sein(erfasse):
    with pytest.raises(psycopg.errors.CheckViolation):
        erfasse("Anna", 0, kennzeichen="d ab 1234")


def test_kennzeichen_hoechstens_8_zeichen(erfasse, zustand):
    erfasse("Anna", 0, kennzeichen="ABC AB 12E")  # 8 Zeichen einschließlich E: erlaubt
    assert zustand("ABC AB 12E") is not None

    with pytest.raises(psycopg.errors.CheckViolation):
        erfasse("Anna", 0, kennzeichen="ABC AB 123E")  # 9 Zeichen


def test_fehlermeldung_nennt_kein_kennzeichen(erfasse):
    # NFA-06: keine Kennzeichen in Fehlermeldungen
    with pytest.raises(psycopg.errors.CheckViolation) as fehler:
        erfasse("Anna", 0, kennzeichen="K CD 99")
    assert "K CD 99" not in str(fehler.value)


def test_ohne_nutzerkontext_keine_operation(app_db, lage):
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        eintraege.erfassen(app_db, uuid.uuid4(), lage["sammlung"], KZ, um(0))
    app_db.rollback()
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        eintraege.entfernen(app_db, lage["sammlung"], KZ, [uuid.uuid4()])


def test_erfassung_ist_unveraenderlich(erfasse, app_db, als):
    erfasse("Anna", 0)
    als("Anna")

    with pytest.raises(psycopg.errors.CheckViolation, match="nur entfernt"):
        app_db.execute("UPDATE erfassung SET erfasst_am = erfasst_am - interval '1 day'")


def test_entfernt_bleibt_entfernt(erfasse, loesche, app_db, als, zustand):
    a = erfasse("Anna", 0)
    loesche("Anna", [a])
    als("Anna")
    app_db.execute("UPDATE erfassung SET entfernt_am = NULL")
    app_db.commit()

    assert not zustand().sichtbar
