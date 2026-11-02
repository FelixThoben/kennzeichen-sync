import pytest

from kennzeichen_client.kennzeichen import UngueltigesKennzeichen
from kennzeichen_client.modell import Sammlung
from kennzeichen_client.zuordnung import KeinePassendeSammlung, zuordnen

ANNA = "00000000-0000-0000-0000-00000000000a"


@pytest.fixture
def drei_sammlungen(db):
    """Zwei eigene AB-Sammlungen und eine CD-Sammlung."""
    for id_, krit, name in [("s1", "AB", "Familie"), ("s2", "AB", "Uni"), ("s3", "CD", "Arbeit")]:
        db.sammlung_speichern(Sammlung(id=id_, kriterium=krit, bezeichnung=name, erstellt_von=ANNA))
    return db


def test_kennzeichen_kommt_in_alle_passenden_sammlungen(drei_sammlungen):
    kennzeichen, sammlungen = zuordnen(drei_sammlungen, "d-ab 1234")

    assert kennzeichen == "D AB 1234"
    assert {s.id for s in sammlungen} == {"s1", "s2"}  # FA-07: beide AB-Sammlungen


def test_ohne_passende_sammlung_kommt_ein_hinweis(drei_sammlungen):
    with pytest.raises(KeinePassendeSammlung):
        zuordnen(drei_sammlungen, "K XY 1")  # FA-08


def test_ungueltige_eingabe_wird_abgelehnt(drei_sammlungen):
    with pytest.raises(UngueltigesKennzeichen):
        zuordnen(drei_sammlungen, "DAB1234")


def test_bei_fehlern_wird_nichts_gespeichert(drei_sammlungen):
    with pytest.raises(KeinePassendeSammlung):
        zuordnen(drei_sammlungen, "K XY 1")

    anzahl = drei_sammlungen.verbindung.execute("SELECT count(*) FROM eintrag").fetchone()[0]
    assert anzahl == 0
