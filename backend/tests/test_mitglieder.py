"""Mitglieder auflisten, einladen, austreten, entfernen; Sammlung löschen."""

import uuid

import pytest


# --- Bausteine nur für diese Datei ---------------------------------------------

@pytest.fixture
def anna(registriere):
    return registriere("Anna")


@pytest.fixture
def ben(registriere):
    return registriere("Ben")


@pytest.fixture
def clara(registriere):
    return registriere("Clara")


@pytest.fixture
def sammlung(client, anna):
    """Eine Sammlung, die Anna angelegt hat. Liefert ihre ID."""
    antwort = client.post(
        "/sammlungen", json={"kriterium": "AB", "bezeichnung": "Annas AB"}, headers=anna["header"]
    )
    return antwort.json()["id"]


def mitglieder_url(sammlung_id, nutzer_id=None):
    url = f"/sammlungen/{sammlung_id}/mitglieder"
    return f"{url}/{nutzer_id}" if nutzer_id else url


def einladen(client, wer, sammlung_id, wen):
    return client.post(mitglieder_url(sammlung_id), json={"nutzer_id": wen["id"]}, headers=wer["header"])


def mitglieds_ids(client, wer, sammlung_id):
    antwort = client.get(mitglieder_url(sammlung_id), headers=wer["header"])
    return {m["id"] for m in antwort.json()}


# --- Auflisten und einladen (FA-04) --------------------------------------------

def test_ersteller_steht_in_der_mitgliederliste(client, anna, sammlung):
    antwort = client.get(mitglieder_url(sammlung), headers=anna["header"])

    assert antwort.status_code == 200
    assert antwort.json() == [{"id": anna["id"], "anzeigename": "Anna", "ist_ersteller": True}]


def test_einladen_macht_sofort_zum_mitglied(client, anna, ben, sammlung):
    antwort = einladen(client, anna, sammlung, ben)

    assert antwort.status_code == 200
    assert {m["id"] for m in antwort.json()} == {anna["id"], ben["id"]}
    # Ben sieht die Sammlung jetzt in seiner eigenen Liste.
    bens_sammlungen = client.get("/sammlungen", headers=ben["header"]).json()
    assert [s["id"] for s in bens_sammlungen] == [sammlung]


def test_eingeladenes_mitglied_darf_selbst_einladen(client, anna, ben, clara, sammlung):
    einladen(client, anna, sammlung, ben)

    antwort = einladen(client, ben, sammlung, clara)

    assert antwort.status_code == 200
    assert mitglieds_ids(client, anna, sammlung) == {anna["id"], ben["id"], clara["id"]}


def test_zweimal_einladen_aendert_nichts(client, anna, ben, sammlung):
    einladen(client, anna, sammlung, ben)
    antwort = einladen(client, anna, sammlung, ben)

    assert antwort.status_code == 200
    assert len(antwort.json()) == 2


def test_unbekannte_nutzer_id_404(client, anna, sammlung):
    antwort = einladen(client, anna, sammlung, {"id": str(uuid.uuid4())})

    assert antwort.status_code == 404
    assert antwort.json() == {"detail": "Nutzer nicht gefunden"}


# --- Nicht-Mitglieder (FA-03) --------------------------------------------------

def test_nichtmitglied_sieht_keine_mitglieder(client, ben, sammlung):
    antwort = client.get(mitglieder_url(sammlung), headers=ben["header"])

    assert antwort.status_code == 404


def test_nichtmitglied_kann_sich_nicht_selbst_einladen(client, anna, ben, sammlung):
    antwort = einladen(client, ben, sammlung, ben)

    assert antwort.status_code == 404
    assert mitglieds_ids(client, anna, sammlung) == {anna["id"]}


def test_fremde_sammlung_ist_nicht_von_ausgedachter_zu_unterscheiden(client, ben, sammlung):
    fremd = client.get(mitglieder_url(sammlung), headers=ben["header"])
    ausgedacht = client.get(mitglieder_url(uuid.uuid4()), headers=ben["header"])

    assert fremd.status_code == ausgedacht.status_code == 404
    assert fremd.json() == ausgedacht.json()


# --- Austreten und entfernen (FA-05) -------------------------------------------

def test_mitglied_kann_austreten(client, anna, ben, sammlung):
    einladen(client, anna, sammlung, ben)

    antwort = client.delete(mitglieder_url(sammlung, ben["id"]), headers=ben["header"])

    assert antwort.status_code == 204
    assert client.get("/sammlungen", headers=ben["header"]).json() == []
    assert client.get(mitglieder_url(sammlung), headers=ben["header"]).status_code == 404


def test_ersteller_kann_nicht_austreten(client, anna, sammlung):
    antwort = client.delete(mitglieder_url(sammlung, anna["id"]), headers=anna["header"])

    assert antwort.status_code == 409
    assert mitglieds_ids(client, anna, sammlung) == {anna["id"]}


def test_ersteller_kann_mitglied_entfernen(client, anna, ben, sammlung):
    einladen(client, anna, sammlung, ben)

    antwort = client.delete(mitglieder_url(sammlung, ben["id"]), headers=anna["header"])

    assert antwort.status_code == 204
    assert mitglieds_ids(client, anna, sammlung) == {anna["id"]}


def test_mitglied_darf_andere_nicht_entfernen(client, anna, ben, clara, sammlung):
    einladen(client, anna, sammlung, ben)
    einladen(client, anna, sammlung, clara)

    gegen_clara = client.delete(mitglieder_url(sammlung, clara["id"]), headers=ben["header"])
    gegen_anna = client.delete(mitglieder_url(sammlung, anna["id"]), headers=ben["header"])

    assert gegen_clara.status_code == gegen_anna.status_code == 403
    assert mitglieds_ids(client, anna, sammlung) == {anna["id"], ben["id"], clara["id"]}


def test_entfernen_eines_nichtmitglieds_404(client, anna, clara, sammlung):
    antwort = client.delete(mitglieder_url(sammlung, clara["id"]), headers=anna["header"])

    assert antwort.status_code == 404


# --- Sammlung löschen ----------------------------------------------------------

def test_nur_ersteller_darf_sammlung_loeschen(client, anna, ben, sammlung):
    einladen(client, anna, sammlung, ben)

    antwort = client.delete(f"/sammlungen/{sammlung}", headers=ben["header"])

    assert antwort.status_code == 403
    assert client.get("/sammlungen", headers=anna["header"]).json() != []


def test_loeschen_entfernt_sammlung_und_mitgliedschaften(client, anna, ben, sammlung, db):
    einladen(client, anna, sammlung, ben)

    antwort = client.delete(f"/sammlungen/{sammlung}", headers=anna["header"])

    assert antwort.status_code == 204
    assert client.get("/sammlungen", headers=anna["header"]).json() == []
    assert client.get("/sammlungen", headers=ben["header"]).json() == []
    rest = db.execute(
        "SELECT count(*) FROM mitgliedschaft WHERE sammlung_id = %s", (sammlung,)
    ).fetchone()[0]
    assert rest == 0


def test_nichtmitglied_kann_fremde_sammlung_nicht_loeschen(client, ben, sammlung):
    antwort = client.delete(f"/sammlungen/{sammlung}", headers=ben["header"])

    assert antwort.status_code == 404
