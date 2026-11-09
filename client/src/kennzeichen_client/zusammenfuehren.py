"""Regeln für das Zusammenführen von Erfassungen (Observed-Remove-Set).

Dieselben Regeln wie auf dem Server (Migration 0007), damit Gerät und Server bei
denselben Operationen zum selben Ergebnis kommen:

- Erfassen fügt eine Erfassung hinzu. Gibt es die Kennung schon, ändert sich nichts.
- Löschen markiert genau die genannten Erfassungen als entfernt. Unbekannte
  Kennungen werden übergangen, entfernt bleibt entfernt.
- Beim Abgleich werden die Erfassungen beider Seiten nach Kennung vereinigt;
  entfernt ist eine Erfassung, sobald sie auf einer Seite entfernt ist.

Es wird nur hinzugefügt und nur als entfernt markiert, nie etwas zurückgenommen.
Deshalb spielt die Reihenfolge keine Rolle (NFA-08), und doppelt Angewendetes
ändert nichts (K6). Die Uhrzeit entscheidet über nichts, sie wird nur angezeigt.

Die Regel "je Nutzer höchstens eine gültige Erfassung" steht nicht hier, sondern
in aktionen.erfassen (Gerät) und im Index erfassung_einmal_je_nutzer (Server).
"""

from collections.abc import Iterable
from dataclasses import replace

from kennzeichen_client.modell import Eintrag, Erfassung


def _mit(eintrag: Eintrag, erfassungen: dict[str, Erfassung]) -> Eintrag:
    """Eintrag mit diesen Erfassungen, nach Kennung sortiert (siehe Eintrag)."""
    return replace(eintrag, erfassungen=tuple(erfassungen[k] for k in sorted(erfassungen)))


def hinzufuegen(
    bestehend: Eintrag | None, sammlung_id: str, kennzeichen: str, erfassung: Erfassung
) -> Eintrag:
    """Eine Erfassung hinzufügen. bestehend=None heißt: Den Eintrag gibt es noch nicht."""
    eintrag = bestehend or Eintrag(sammlung_id, kennzeichen)
    erfassungen = {e.id: e for e in eintrag.erfassungen}
    if erfassung.id in erfassungen:
        return eintrag  # schon bekannt, etwa doppelt geliefert
    erfassungen[erfassung.id] = erfassung
    return _mit(eintrag, erfassungen)


def entfernen(bestehend: Eintrag, ids: Iterable[str]) -> Eintrag:
    """Die genannten Erfassungen als entfernt markieren."""
    ids = set(ids)
    erfassungen = {
        e.id: replace(e, entfernt=True) if e.id in ids else e for e in bestehend.erfassungen
    }
    return _mit(bestehend, erfassungen)


def vereinigen(a: Eintrag | None, b: Eintrag | None) -> Eintrag:
    """Zwei Stände desselben Eintrags zusammenführen, etwa lokal und vom Server."""
    if a is None or b is None:
        return a or b
    erfassungen = {e.id: e for e in a.erfassungen}
    for e in b.erfassungen:
        if e.id in erfassungen:
            erfassungen[e.id] = replace(e, entfernt=e.entfernt or erfassungen[e.id].entfernt)
        else:
            erfassungen[e.id] = e
    return _mit(a, erfassungen)
