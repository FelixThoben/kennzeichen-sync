import pytest

from kennzeichen_client.kennzeichen import UngueltigesKennzeichen, kriterium, normalisieren


@pytest.mark.parametrize(
    "eingabe, erwartet",
    [
        ("D AB 1234", "D AB 1234"),
        ("  d  ab 1234 ", "D AB 1234"),   # Leerzeichen und Kleinschreibung
        ("d-ab-1234", "D AB 1234"),       # Bindestriche
        ("D-AB 1234", "D AB 1234"),
        ("lö ab 1", "LÖ AB 1"),           # Umlaut im Unterscheidungszeichen
        ("B X 1E", "B X 1E"),             # ein Erkennungsbuchstabe, E-Kennzeichen
        ("m ab 99h", "M AB 99H"),         # H-Kennzeichen
        ("ABC DE 123", "ABC DE 123"),     # genau 8 Zeichen
        ("ABC DE 12E", "ABC DE 12E"),     # 8 Zeichen einschließlich E
    ],
)
def test_gueltige_eingaben_werden_normalisiert(eingabe, erwartet):
    assert normalisieren(eingabe) == erwartet


@pytest.mark.parametrize(
    "eingabe",
    [
        "",
        "DAB1234",        # ohne Trennung nicht eindeutig zuzuordnen
        "D AB 0123",      # führende Null
        "D AB 12345",     # Zahl zu lang
        "ABCD A 1",       # Unterscheidungszeichen zu lang
        "D ÄB 1",         # Umlaut nur im ersten Teil erlaubt
        "D AB 1X",        # nur E oder H als Zusatz
        "D A1 12",
        "ABC DE 1234",    # 9 Zeichen, höchstens 8 erlaubt
        "ABC DE 123E",    # 9 Zeichen, der Zusatz E zählt mit
    ],
)
def test_ungueltige_eingaben_werden_abgelehnt(eingabe):
    with pytest.raises(UngueltigesKennzeichen):
        normalisieren(eingabe)


def test_fehlermeldung_nennt_kein_kennzeichen():
    with pytest.raises(UngueltigesKennzeichen) as fehler:
        normalisieren("D AB 0123")
    assert "0123" not in str(fehler.value)  # NFA-06


def test_kriterium_ist_der_mittlere_teil():
    assert kriterium("D AB 1234") == "AB"
    assert kriterium("B X 1E") == "X"
