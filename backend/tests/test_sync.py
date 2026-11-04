"""Abgleich: Push und Pull über die API (Abschnitt 4.3.2) und Löschgrenze (4.3.3)."""

import uuid
from datetime import datetime, timedelta, timezone

import pytest


def vor(**dauer):
    """Ein Zeitpunkt in der Vergangenheit, z. B. vor(minutes=5) oder vor(days=40)."""
    return datetime.now(timezone.utc) - timedelta(**dauer)


def op(art, sammlung_id, zeitpunkt=None, **felder):
    """Eine Operation, wie das Gerät sie schickt."""
    return {
        "op_id": str(uuid.uuid4()),
        "art": art,
        "sammlung_id": str(sammlung_id),
        "zeitpunkt": (zeitpunkt or vor(minutes=1)).isoformat(),
        **felder,
    }


@pytest.fixture
def push(client):
    def _push(wer, *ops):
        antwort = client.post("/sync/push", json={"operationen": list(ops)}, headers=wer["header"])
        assert antwort.status_code == 200, antwort.text
        return {e["op_id"]: (e["status"], e["grund"]) for e in antwort.json()["ergebnisse"]}
    return _push


@pytest.fixture
def pull(client):
    def _pull(wer, seit=None, bekannte=()):
        body = {"seit": seit.isoformat() if seit else None, "bekannte_sammlungen": [str(b) for b in bekannte]}
        antwort = client.post("/sync/pull", json=body, headers=wer["header"])
        assert antwort.status_code == 200, antwort.text
        return antwort.json()
    return _pull


@pytest.fixture
def anna(registriere):
    return registriere("Anna")


@pytest.fixture
def ben(registriere):
    return registriere("Ben")


@pytest.fixture
def annas_sammlung(push, anna):
    """Anna legt per Push die Sammlung AB an und erfasst zwei Kennzeichen."""
    s = uuid.uuid4()
    push(anna,
         op("sammlung_anlegen", s, kriterium="AB", bezeichnung="Familie"),
         op("erfassen", s, kennzeichen="D AB 1"),
         op("erfassen", s, kennzeichen="D AB 2"))
    return s


def kennzeichen(pull_antwort):
    return sorted(e["kennzeichen"] for e in pull_antwort["eintraege"])


def ohne_trigger(db, sql, parameter=()):
    """Schreibt als postgres an den Triggern vorbei.

    Der Wächter (Migration 0004) setzt geaendert_am bei jeder Änderung auf
    "jetzt". Um "alte" Einträge zu simulieren, muss ein Test ihn kurz umgehen.
    session_replication_role = replica schaltet Trigger für diese Verbindung ab
    (nur für Superuser erlaubt, also nicht für app_user).
    """
    db.execute("SET session_replication_role = replica")
    try:
        db.execute(sql, parameter)
    finally:
        db.execute("SET session_replication_role = origin")


# --- Push ----------------------------------------------------------------------

def test_push_sammlung_anlegen_und_darin_erfassen(push, client, anna):
    s = uuid.uuid4()
    anlegen = op("sammlung_anlegen", s, kriterium="AB", bezeichnung="Familie")
    erfassen = op("erfassen", s, kennzeichen="D AB 1234")

    ergebnis = push(anna, anlegen, erfassen)

    assert ergebnis == {anlegen["op_id"]: ("angenommen", None), erfassen["op_id"]: ("angenommen", None)}
    assert [x["id"] for x in client.get("/sammlungen", headers=anna["header"]).json()] == [str(s)]


def test_push_doppelt_gesendet_aendert_nichts(push, anna, annas_sammlung, db):
    vorher = db.execute("SELECT kennzeichen, geaendert_am FROM eintrag ORDER BY 1").fetchall()
    ops = [op("erfassen", annas_sammlung, kennzeichen="D AB 1", zeitpunkt=vor(minutes=1))]

    push(anna, *ops)
    zweites_mal = push(anna, *ops)  # z. B. weil die erste Antwort verloren ging

    assert all(status == "angenommen" for status, _ in zweites_mal.values())
    nachher = db.execute("SELECT kennzeichen, geaendert_am FROM eintrag ORDER BY 1").fetchall()
    assert len(nachher) == len(vorher) == 2


def test_push_abgelehnte_operation_reisst_andere_nicht_mit(push, anna, ben, annas_sammlung, db):
    bens = uuid.uuid4()
    push(ben, op("sammlung_anlegen", bens, kriterium="AB", bezeichnung="Bens"))

    fremd = op("erfassen", bens, kennzeichen="D AB 7")                 # Anna ist kein Mitglied
    passt_nicht = op("erfassen", annas_sammlung, kennzeichen="K CD 1")  # falsches Kriterium
    gut = op("erfassen", annas_sammlung, kennzeichen="D AB 3")

    ergebnis = push(anna, fremd, passt_nicht, gut)

    assert ergebnis[fremd["op_id"]] == ("abgelehnt", "kein_zugriff")
    assert ergebnis[passt_nicht["op_id"]] == ("abgelehnt", "ungueltig")
    assert ergebnis[gut["op_id"]] == ("angenommen", None)
    assert db.execute("SELECT count(*) FROM eintrag WHERE kennzeichen = 'D AB 3'").fetchone()[0] == 1
    assert db.execute("SELECT count(*) FROM eintrag WHERE kennzeichen = 'D AB 7'").fetchone()[0] == 0


def test_push_fremde_sammlungs_id(push, ben, annas_sammlung):
    anlegen = op("sammlung_anlegen", annas_sammlung, kriterium="AB", bezeichnung="geklaut")

    assert push(ben, anlegen)[anlegen["op_id"]] == ("abgelehnt", "id_vergeben")


def test_push_ohne_token(client):
    antwort = client.post("/sync/push", json={"operationen": []})

    assert antwort.status_code == 401


def test_push_unbekannte_art(client, anna):
    antwort = client.post(
        "/sync/push", json={"operationen": [op("bearbeiten", uuid.uuid4())]}, headers=anna["header"]
    )

    assert antwort.status_code == 422


def test_push_ohne_zeitzone(client, anna):
    ohne = op("erfassen", uuid.uuid4(), kennzeichen="D AB 1")
    ohne["zeitpunkt"] = "2026-11-01T10:00:00"  # mehrdeutig: welche Zeitzone?

    antwort = client.post("/sync/push", json={"operationen": [ohne]}, headers=anna["header"])

    assert antwort.status_code == 422


# --- Pull ----------------------------------------------------------------------

def test_erster_pull_liefert_alles_eigene(pull, push, anna, ben, annas_sammlung):
    bens = uuid.uuid4()
    push(ben, op("sammlung_anlegen", bens, kriterium="AB", bezeichnung="Bens"),
         op("erfassen", bens, kennzeichen="D AB 9"))

    antwort = pull(anna)

    assert antwort["vollstaendig"] is True
    assert [s["id"] for s in antwort["sammlungen"]] == [str(annas_sammlung)]
    assert kennzeichen(antwort) == ["D AB 1", "D AB 2"]  # Bens Eintrag nicht (RLS)


def test_pull_liefert_nur_aenderungen_seit_stand(pull, push, anna, annas_sammlung, db):
    ohne_trigger(db, "UPDATE eintrag SET geaendert_am = now() - interval '1 hour'")  # als wären sie alt
    stand = vor(minutes=30)

    assert kennzeichen(pull(anna, stand, [annas_sammlung])) == []

    push(anna, op("erfassen", annas_sammlung, kennzeichen="D AB 3"))
    antwort = pull(anna, stand, [annas_sammlung])

    assert antwort["vollstaendig"] is False
    assert kennzeichen(antwort) == ["D AB 3"]


def test_pull_mit_ueberlappung(pull, anna, annas_sammlung, db):
    """Eine Änderung kurz VOR dem Stand X wird trotzdem geliefert (später
    abgeschlossene Transaktion)."""
    stand = vor(minutes=10)
    ohne_trigger(db, "UPDATE eintrag SET geaendert_am = %s WHERE kennzeichen = 'D AB 1'",
                 (stand - timedelta(seconds=30),))
    ohne_trigger(db, "UPDATE eintrag SET geaendert_am = %s WHERE kennzeichen = 'D AB 2'",
                 (stand - timedelta(hours=1),))

    assert kennzeichen(pull(anna, stand, [annas_sammlung])) == ["D AB 1"]


def test_pull_neue_sammlung_kommt_vollstaendig(client, pull, anna, ben, annas_sammlung, db):
    ohne_trigger(db, "UPDATE eintrag SET geaendert_am = now() - interval '1 hour'")
    client.post(f"/sammlungen/{annas_sammlung}/mitglieder", json={"nutzer_id": ben["id"]}, headers=anna["header"])

    antwort = pull(ben, vor(minutes=30), bekannte=[])  # Ben kennt die Sammlung noch nicht

    assert [s["id"] for s in antwort["sammlungen"]] == [str(annas_sammlung)]
    assert kennzeichen(antwort) == ["D AB 1", "D AB 2"]  # auch die alten Einträge


def test_entfernte_sammlung_fehlt_im_pull(client, pull, anna, ben, annas_sammlung):
    client.post(f"/sammlungen/{annas_sammlung}/mitglieder", json={"nutzer_id": ben["id"]}, headers=anna["header"])
    client.delete(f"/sammlungen/{annas_sammlung}/mitglieder/{ben['id']}", headers=anna["header"])

    antwort = pull(ben, vor(minutes=30), bekannte=[annas_sammlung])

    assert antwort["sammlungen"] == []  # -> Gerät löscht die lokalen Daten (NFA-03)
    assert antwort["eintraege"] == []


def test_stand_ist_serverzeit(pull, anna):
    vorher = datetime.now(timezone.utc)
    stand = datetime.fromisoformat(pull(anna)["stand"])

    assert abs(stand - vorher) < timedelta(seconds=5)


# --- Löschgrenze (4.3.3) -------------------------------------------------------

def eintrag_setzen(db, sammlung_id, kz, erfasst, geloescht, nutzer_id):
    db.execute(
        """
        INSERT INTO eintrag (sammlung_id, kennzeichen, erfasst_am, erfasst_von,
                             zuletzt_erfasst_am, zuletzt_erfasst_von, geloescht_am)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        """,
        (sammlung_id, kz, erfasst, nutzer_id, erfasst, nutzer_id, geloescht),
    )


def test_aufraeumen_entfernt_nur_alte_loeschmarker(anna, annas_sammlung, db):
    s, a = annas_sammlung, anna["id"]
    eintrag_setzen(db, s, "D AB 10", vor(days=41), vor(days=40), a)  # alt gelöscht -> weg
    eintrag_setzen(db, s, "D AB 11", vor(days=11), vor(days=10), a)  # jung gelöscht -> bleibt
    eintrag_setzen(db, s, "D AB 12", vor(days=39), vor(days=40), a)  # danach neu erfasst -> bleibt

    entfernt = db.execute("SELECT loeschmarker_aufraeumen()").fetchone()[0]

    assert entfernt == 1
    rest = {z[0] for z in db.execute("SELECT kennzeichen FROM eintrag")}
    assert "D AB 10" not in rest and {"D AB 11", "D AB 12"} <= rest
    grenze = db.execute("SELECT grenze FROM loeschgrenze").fetchone()[0]
    assert abs(grenze - vor(days=30)) < timedelta(minutes=1)


def test_operation_vor_loeschgrenze_wird_abgelehnt(push, anna, annas_sammlung, db):
    db.execute("SELECT loeschmarker_aufraeumen()")
    alt = op("erfassen", annas_sammlung, zeitpunkt=vor(days=40), kennzeichen="D AB 5")
    neu = op("erfassen", annas_sammlung, zeitpunkt=vor(days=20), kennzeichen="D AB 6")

    ergebnis = push(anna, alt, neu)

    assert ergebnis[alt["op_id"]] == ("abgelehnt", "zu_alt")
    assert ergebnis[neu["op_id"]] == ("angenommen", None)  # die letzten 30 Tage gehen durch


def test_stand_vor_loeschgrenze_liefert_alles(pull, anna, annas_sammlung, db):
    ohne_trigger(db, "UPDATE eintrag SET geaendert_am = now() - interval '40 days'")
    db.execute("SELECT loeschmarker_aufraeumen()")

    antwort = pull(anna, vor(days=35), [annas_sammlung])

    assert antwort["vollstaendig"] is True
    assert kennzeichen(antwort) == ["D AB 1", "D AB 2"]


def test_app_user_darf_nicht_aufraeumen(app_db):
    import psycopg

    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        app_db.execute("SELECT loeschmarker_aufraeumen()")
