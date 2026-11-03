"""Was der Nutzer auf dem Gerät tun kann, auch ohne Verbindung (NFA-07).

Jede Aktion wird sofort in der lokalen Datenbank angewendet und zusätzlich ins
Änderungsprotokoll geschrieben, und zwar in EINER Transaktion: Entweder ist
beides gespeichert oder nichts. Übertragen wird erst beim Abgleich (sync.py).
"""

import re
from datetime import datetime, timezone
from uuid import uuid4

from kennzeichen_client.lokale_db import LokaleDatenbank
from kennzeichen_client.modell import Eintrag, Operation, Sammlung
from kennzeichen_client.zuordnung import zuordnen
from kennzeichen_client.zusammenfuehren import anwenden

# Wie auf dem Server: Kriterium 1-2 Großbuchstaben, Bezeichnung 1-100 Zeichen.
KRITERIUM = re.compile(r"[A-Z]{1,2}")


class NichtAngemeldet(Exception):
    """Auf diesem Gerät ist noch kein Nutzer hinterlegt."""


class EintragNichtGefunden(Exception):
    """Das Kennzeichen ist in dieser Sammlung nicht (mehr) vorhanden."""


class UngueltigeSammlung(ValueError):
    """Kriterium oder Bezeichnung entsprechen nicht den Regeln."""


def _jetzt() -> datetime:
    return datetime.now(timezone.utc)


def _nutzer(db: LokaleDatenbank) -> str:
    nutzer_id = db.nutzer_id()
    if nutzer_id is None:
        raise NichtAngemeldet("Kein Nutzer angemeldet")
    return nutzer_id


def _neue_id() -> str:
    return str(uuid4())


def erfassen(db: LokaleDatenbank, eingabe: str, zeitpunkt: datetime | None = None) -> list[Eintrag]:
    """Kennzeichen erfassen: in jeder passenden eigenen Sammlung ein Eintrag (FA-06, FA-07).

    Gibt es keine passende Sammlung, löst zuordnen() KeinePassendeSammlung aus,
    und es wird nichts gespeichert (FA-08). Ist das Kennzeichen schon da, wird
    nur die letzte Erfassung aktualisiert; es entsteht kein zweiter Eintrag (FA-11).
    """
    nutzer_id = _nutzer(db)
    zeit = zeitpunkt or _jetzt()
    kennzeichen, sammlungen = zuordnen(db, eingabe)

    ergebnis = []
    with db.transaktion():
        for sammlung in sammlungen:
            bisher = db.eintrag_lesen(sammlung.id, kennzeichen)
            neu = anwenden(bisher, sammlung.id, kennzeichen, "erfassen", zeit, nutzer_id)
            db.eintrag_schreiben(neu)
            db.protokoll_anhaengen(
                Operation(_neue_id(), "erfassen", sammlung.id, zeit, kennzeichen=kennzeichen)
            )
            ergebnis.append(neu)
    return ergebnis


def loeschen(
    db: LokaleDatenbank, sammlung_id: str, kennzeichen: str, zeitpunkt: datetime | None = None
) -> Eintrag:
    """Eintrag löschen, nur in dieser einen Sammlung (FA-09). Setzt den Löschmarker."""
    nutzer_id = _nutzer(db)
    zeit = zeitpunkt or _jetzt()

    bisher = db.eintrag_lesen(sammlung_id, kennzeichen)
    if bisher is None or not bisher.sichtbar:
        raise EintragNichtGefunden("Eintrag nicht vorhanden")

    neu = anwenden(bisher, sammlung_id, kennzeichen, "loeschen", zeit, nutzer_id)
    with db.transaktion():
        db.eintrag_schreiben(neu)
        db.protokoll_anhaengen(
            Operation(_neue_id(), "loeschen", sammlung_id, zeit, kennzeichen=kennzeichen)
        )
    return neu


def sammlung_anlegen(
    db: LokaleDatenbank, kriterium: str, bezeichnung: str, zeitpunkt: datetime | None = None
) -> Sammlung:
    """Neue Sammlung anlegen, auch offline (NFA-07). Die Kennung erzeugt das Gerät."""
    nutzer_id = _nutzer(db)
    zeit = zeitpunkt or _jetzt()

    kriterium = kriterium.strip().upper()
    bezeichnung = bezeichnung.strip()
    if not KRITERIUM.fullmatch(kriterium) or not 1 <= len(bezeichnung) <= 100:
        raise UngueltigeSammlung("Kriterium oder Bezeichnung ungültig")

    sammlung = Sammlung(id=_neue_id(), kriterium=kriterium, bezeichnung=bezeichnung, erstellt_von=nutzer_id)
    with db.transaktion():
        db.sammlung_speichern(sammlung)
        db.protokoll_anhaengen(
            Operation(_neue_id(), "sammlung_anlegen", sammlung.id, zeit,
                      kriterium=kriterium, bezeichnung=bezeichnung)
        )
    return sammlung
