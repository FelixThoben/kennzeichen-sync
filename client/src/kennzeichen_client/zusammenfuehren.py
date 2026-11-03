"""Eine Operation mit einem bestehenden Eintrag zusammenführen (LWW-element-Set).

Dieselbe Regel wie die Datenbankfunktion eintrag_anwenden auf dem Server
(Migration 0004), damit Gerät und Server bei denselben Operationen zum selben
Ergebnis kommen:

- erste Erfassung  = frühester Zeitpunkt, bei Gleichstand kleinere Nutzer-ID
- letzte Erfassung = spätester Zeitpunkt, bei Gleichstand größere Nutzer-ID
- Löschmarker      = spätester Löschzeitpunkt

Weil nur Minimum und Maximum gebildet werden, spielt die Reihenfolge der
Operationen keine Rolle (NFA-08), und eine doppelte Operation ändert nichts.

Nutzer-IDs werden als Text verglichen. Das entspricht der Sortierung von UUIDs in
PostgreSQL, solange sie in der üblichen Schreibweise (Kleinbuchstaben) vorliegen.
"""

from dataclasses import replace
from datetime import datetime

from kennzeichen_client.modell import Eintrag


def anwenden(
    bestehend: Eintrag | None,
    sammlung_id: str,
    kennzeichen: str,
    art: str,
    zeitpunkt: datetime,
    nutzer_id: str,
) -> Eintrag:
    """Liefert den neuen Zustand des Eintrags. bestehend=None heißt: gibt es noch nicht."""
    if bestehend is None:
        bestehend = Eintrag(sammlung_id, kennzeichen, None, None, None, None, None)

    if art == "erfassen":
        neu = (zeitpunkt, nutzer_id)

        erste = (bestehend.erfasst_am, bestehend.erfasst_von)
        if bestehend.erfasst_am is None or neu < erste:
            erste = neu

        letzte = (bestehend.zuletzt_erfasst_am, bestehend.zuletzt_erfasst_von)
        if bestehend.zuletzt_erfasst_am is None or neu > letzte:
            letzte = neu

        return replace(
            bestehend,
            erfasst_am=erste[0], erfasst_von=erste[1],
            zuletzt_erfasst_am=letzte[0], zuletzt_erfasst_von=letzte[1],
        )

    if art == "loeschen":
        if bestehend.geloescht_am is None or zeitpunkt > bestehend.geloescht_am:
            return replace(bestehend, geloescht_am=zeitpunkt)
        return bestehend

    raise ValueError("Unbekannte Art der Operation")
