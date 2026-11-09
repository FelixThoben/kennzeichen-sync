"""Was der Nutzer auf dem Gerät tun kann, auch ohne Verbindung (NFA-07).

Jede Aktion wird sofort in der lokalen Datenbank angewendet und zusätzlich ins
Änderungsprotokoll geschrieben, und zwar in EINER Transaktion: Entweder ist
beides gespeichert oder nichts. Übertragen wird erst beim Abgleich (sync.py).
"""

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import uuid4

from kennzeichen_client.lokale_db import LokaleDatenbank
from kennzeichen_client.modell import Eintrag, Erfassung, Operation, Sammlung
from kennzeichen_client.zuordnung import zuordnen
from kennzeichen_client.zusammenfuehren import entfernen, hinzufuegen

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


@dataclass(frozen=True)
class Erfasst:
    """Ergebnis von erfassen() für eine Sammlung.

    neu=False heißt: Der Nutzer hatte das Kennzeichen hier schon erfasst; die App
    zeigt dann "schon von dir erfasst".
    """

    eintrag: Eintrag
    neu: bool


def erfassen(db: LokaleDatenbank, eingabe: str, zeitpunkt: datetime | None = None) -> list[Erfasst]:
    """Kennzeichen erfassen: in jeder passenden eigenen Sammlung (FA-06, FA-07).

    Gibt es keine passende Sammlung, löst zuordnen() KeinePassendeSammlung aus,
    und es wird nichts gespeichert (FA-08). Je Sammlung entsteht eine neue
    Erfassung mit eigener Kennung, außer der Nutzer hat das Kennzeichen dort schon
    gültig erfasst (höchstens eine Erfassung je Nutzer). Haben es andere erfasst,
    kommt die eigene Erfassung hinzu; einen zweiten Eintrag gibt es nie (FA-11).
    """
    nutzer_id = _nutzer(db)
    zeit = zeitpunkt or _jetzt()
    kennzeichen, sammlungen = zuordnen(db, eingabe)
    ergebnis = []
    with db.transaktion():
        for sammlung in sammlungen:
            bisher = db.eintrag_lesen(sammlung.id, kennzeichen)
            if bisher is not None and bisher.gueltig_erfasst_von(nutzer_id):
                ergebnis.append(Erfasst(bisher, neu=False))
                continue
            op_id = _neue_id()  # zugleich die Kennung der Erfassung
            neu = hinzufuegen(bisher, sammlung.id, kennzeichen, Erfassung(op_id, zeit, nutzer_id))
            db.eintrag_schreiben(neu)
            db.protokoll_anhaengen(
                Operation(op_id, "erfassen", sammlung.id, zeit, kennzeichen=kennzeichen)
            )
            ergebnis.append(Erfasst(neu, neu=True))
    return ergebnis


def loeschen(
    db: LokaleDatenbank, sammlung_id: str, kennzeichen: str, zeitpunkt: datetime | None = None
) -> Eintrag:
    """Eintrag löschen, nur in dieser einen Sammlung (FA-09).

    Entfernt werden genau die Erfassungen, die das Gerät jetzt kennt (FA-12). Ihre
    Kennungen gehen mit der Operation an den Server.
    """
    _nutzer(db)
    zeit = zeitpunkt or _jetzt()
    bisher = db.eintrag_lesen(sammlung_id, kennzeichen)
    if bisher is None or not bisher.sichtbar:
        raise EintragNichtGefunden("Eintrag nicht vorhanden")
    ids = tuple(e.id for e in bisher.gueltige)
    neu = entfernen(bisher, ids)
    with db.transaktion():
        db.eintrag_schreiben(neu)
        db.protokoll_anhaengen(
            Operation(_neue_id(), "loeschen", sammlung_id, zeit, kennzeichen=kennzeichen, erfassungen=ids)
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
