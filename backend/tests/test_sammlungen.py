import uuid

import pytest


def neue_sammlung(kriterium="AB", bezeichnung="Düsseldorf AB", sammlung_id=None):
    """Hilfsfunktion: Anfragedaten für eine Sammlung."""
    return {
        "id": str(sammlung_id or uuid.uuid4()),
        "kriterium": kriterium,
        "bezeichnung": bezeichnung,
    }


def test_anlegen_liefert_sammlung(client, registriere):
    anna = registriere("Anna")
    daten = neue_sammlung()

    antwort = client.post("/sammlungen", json=daten, headers=anna["header"])

    assert antwort.status_code == 201
    assert antwort.json() == {**daten, "erstellt_von": anna["id"]}


def test_ersteller_wird_mitglied(client, registriere, db):
    anna = registriere("Anna")
    daten = neue_sammlung()

    client.post("/sammlungen", json=daten, headers=anna["header"])

    mitglieder = db.execute(
        "SELECT nutzer_id::text FROM mitgliedschaft WHERE sammlung_id = %s", (daten["id"],)
    ).fetchall()
    assert mitglieder == [(anna["id"],)]


def test_kriterium_wird_grossgeschrieben(client, registriere):
    anna = registriere("Anna")

    antwort = client.post("/sammlungen", json=neue_sammlung(kriterium=" ab "), headers=anna["header"])

    assert antwort.json()["kriterium"] == "AB"


def test_zweimal_gleiche_id_ist_idempotent(client, registriere, db):
    anna = registriere("Anna")
    daten = neue_sammlung()

    erste = client.post("/sammlungen", json=daten, headers=anna["header"])
    zweite = client.post("/sammlungen", json=daten, headers=anna["header"])

    assert erste.status_code == 201
    assert zweite.status_code == 200
    assert zweite.json() == erste.json()
    assert db.execute("SELECT count(*) FROM sammlung").fetchone()[0] == 1
    assert db.execute("SELECT count(*) FROM mitgliedschaft").fetchone()[0] == 1


def test_fremde_id_wird_abgelehnt(client, registriere, db):
    anna = registriere("Anna")
    ben = registriere("Ben")
    daten = neue_sammlung()
    client.post("/sammlungen", json=daten, headers=anna["header"])

    antwort = client.post("/sammlungen", json=daten, headers=ben["header"])

    assert antwort.status_code == 409
    # Ben ist dadurch NICHT Mitglied geworden.
    mitglieder = db.execute(
        "SELECT nutzer_id::text FROM mitgliedschaft WHERE sammlung_id = %s", (daten["id"],)
    ).fetchall()
    assert mitglieder == [(anna["id"],)]


def test_mehrere_sammlungen_mit_gleichem_kriterium(client, registriere):
    # Kern des Sammlungsbegriffs: Ein Kriterium kann mehrere Sammlungen haben.
    anna = registriere("Anna")
    ben = registriere("Ben")

    a = client.post("/sammlungen", json=neue_sammlung("AB", "Annas AB"), headers=anna["header"])
    b = client.post("/sammlungen", json=neue_sammlung("AB", "Bens AB"), headers=ben["header"])

    assert a.status_code == b.status_code == 201
    assert a.json()["id"] != b.json()["id"]


def test_liste_zeigt_nur_eigene_sammlungen(client, registriere):
    anna = registriere("Anna")
    ben = registriere("Ben")
    annas = client.post("/sammlungen", json=neue_sammlung(), headers=anna["header"]).json()

    assert client.get("/sammlungen", headers=anna["header"]).json() == [annas]
    assert client.get("/sammlungen", headers=ben["header"]).json() == []


@pytest.mark.parametrize("kriterium", ["", "ABC", "A1", "Ä", "A B"])
def test_ungueltiges_kriterium_422(client, registriere, kriterium):
    anna = registriere("Anna")

    antwort = client.post(
        "/sammlungen", json=neue_sammlung(kriterium=kriterium), headers=anna["header"]
    )

    assert antwort.status_code == 422


def test_anlegen_ohne_token_401(client):
    antwort = client.post("/sammlungen", json=neue_sammlung())

    assert antwort.status_code == 401
