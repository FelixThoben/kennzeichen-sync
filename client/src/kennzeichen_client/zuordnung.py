"""Ein erfasstes Kennzeichen den passenden eigenen Sammlungen zuordnen (FA-07, FA-08).

Der Nutzer wählt keine Sammlung aus. Das Kriterium wird aus dem Kennzeichen
abgelesen, und das Kennzeichen gehört in jede eigene Sammlung mit diesem Kriterium.
"""

from kennzeichen_client.kennzeichen import kriterium, normalisieren
from kennzeichen_client.lokale_db import LokaleDatenbank
from kennzeichen_client.modell import Sammlung


class KeinePassendeSammlung(Exception):
    """Der Nutzer hat keine Sammlung mit diesem Kriterium (FA-08).

    Die App zeigt dann einen Hinweis, und es wird nichts gespeichert. Ob andere
    Nutzer Sammlungen mit diesem Kriterium haben, weiß das Gerät gar nicht.
    """


def zuordnen(db: LokaleDatenbank, eingabe: str) -> tuple[str, list[Sammlung]]:
    """Normalisiert die Eingabe und liefert sie mit allen passenden eigenen Sammlungen.

    Löst UngueltigesKennzeichen oder KeinePassendeSammlung aus.
    """
    kennzeichen = normalisieren(eingabe)
    sammlungen = db.passende_sammlungen(kriterium(kennzeichen))
    if not sammlungen:
        raise KeinePassendeSammlung("Keine passende eigene Sammlung")
    return kennzeichen, sammlungen
