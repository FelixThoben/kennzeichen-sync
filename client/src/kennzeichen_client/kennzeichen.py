"""Schreibweise von Kennzeichen vereinheitlichen und prüfen (FA-06).

Normalform: Großbuchstaben, die drei Teile durch genau ein Leerzeichen getrennt,
z. B. "D AB 1234" oder "D AB 1234E". Dasselbe Muster prüft die Datenbank auf
dem Server (CHECK in Migration 0001). Der Client formt um, der Server prüft nur.
"""

import re

# Unterscheidungszeichen (1-3 Buchstaben, Umlaute erlaubt), Erkennungsbuchstaben
# (1-2, das Sammelkriterium), Zahl ohne führende Null, optional E oder H.
MUSTER = re.compile(r"[A-ZÄÖÜ]{1,3} [A-Z]{1,2} [1-9][0-9]{0,3}[EH]?")

# Ein Kennzeichen umfasst insgesamt höchstens 8 Zeichen: Unterscheidungszeichen,
# Erkennungsnummer und ein Zusatz E oder H zählen mit, Leerzeichen nicht.
MAX_ZEICHEN = 8


def _zeichenzahl(kennzeichen: str) -> int:
    """Zeichen ohne Leerzeichen, z. B. "D AB 1234E" -> 8."""
    return len(kennzeichen.replace(" ", ""))


class UngueltigesKennzeichen(ValueError):
    """Die Eingabe lässt sich nicht in die Normalform bringen."""


def normalisieren(eingabe: str) -> str:
    """Bringt eine Eingabe in die Normalform, z. B. " d-ab  1234 " -> "D AB 1234".

    Bindestriche werden wie Leerzeichen behandelt, weil Kennzeichen häufig so
    geschrieben werden ("D-AB 1234").
    """
    text = eingabe.upper().replace("-", " ")
    text = " ".join(text.split())  # Leerzeichen am Rand weg, mehrfache zu einem
    if not MUSTER.fullmatch(text) or _zeichenzahl(text) > MAX_ZEICHEN:
        # Bewusst ohne das Kennzeichen in der Meldung (NFA-06).
        raise UngueltigesKennzeichen("Ungültiges Kennzeichen")
    return text


def kriterium(kennzeichen: str) -> str:
    """Sammelkriterium = mittlerer Teil eines normalisierten Kennzeichens."""
    return kennzeichen.split(" ")[1]
