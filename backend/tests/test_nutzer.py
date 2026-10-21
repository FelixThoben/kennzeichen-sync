from app.auth import token_hash


def test_registrieren_liefert_id_und_token(client):
    antwort = client.post("/nutzer", json={"anzeigename": "Anna"})

    assert antwort.status_code == 201
    daten = antwort.json()
    assert daten["anzeigename"] == "Anna"
    assert daten["id"]
    assert len(daten["token"]) >= 40


def test_token_wird_nur_als_hash_gespeichert(client, db):
    token = client.post("/nutzer", json={"anzeigename": "Anna"}).json()["token"]

    gespeichert = db.execute("SELECT token_hash FROM zugang").fetchone()[0]
    assert gespeichert == token_hash(token)
    assert gespeichert != token.encode()


def test_anzeigenamen_duerfen_sich_doppeln(registriere):
    anna1 = registriere("Anna")
    anna2 = registriere("Anna")

    assert anna1["id"] != anna2["id"]


def test_leerer_anzeigename_wird_abgelehnt(client):
    antwort = client.post("/nutzer", json={"anzeigename": "   "})

    assert antwort.status_code == 422


def test_ich_mit_token(client, registriere):
    anna = registriere("Anna")

    antwort = client.get("/ich", headers=anna["header"])

    assert antwort.status_code == 200
    assert antwort.json() == {"id": anna["id"], "anzeigename": "Anna"}


def test_ich_ohne_token_401(client):
    antwort = client.get("/ich")

    assert antwort.status_code == 401


def test_ich_mit_falschem_token_401(client):
    antwort = client.get("/ich", headers={"Authorization": "Bearer ausgedacht"})

    assert antwort.status_code == 401
