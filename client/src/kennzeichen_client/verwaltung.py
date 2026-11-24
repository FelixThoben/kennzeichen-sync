"""Aktionen, die eine Verbindung brauchen (Abschnitt 4.1.4): registrieren,
anmelden und Sammlungen verwalten.

Einladen, Entfernen, Austreten und Löschen verändern, wer auf eine Sammlung
zugreifen darf. Sie laufen deshalb nicht über das Änderungsprotokoll, sondern
direkt über die API. Ohne Verbindung scheitern sie mit VerbindungsFehler, ohne
dass sich lokal etwas ändert.
"""

from kennzeichen_client.lokale_db import LokaleDatenbank
from kennzeichen_client.modell import Mitglied
from kennzeichen_client.sync import ServerFehler, Verbindung


def registrieren(db: LokaleDatenbank, server_url: str, anzeigename: str, verbindung: Verbindung | None = None) -> str:
    """Neuen Nutzer anlegen und auf diesem Gerät anmelden. Liefert die Nutzer-ID.

    Das Token zeigt der Server nur in dieser einen Antwort; es wird lokal gespeichert.
    """
    verbindung = verbindung or Verbindung(server_url, token=None)
    antwort = verbindung.anfrage("POST", "/nutzer", {"anzeigename": anzeigename})
    db.anmelden(server_url, antwort["id"], antwort["token"])
    return antwort["id"]


def anmelden(db: LokaleDatenbank, server_url: str, schluessel: str, verbindung: Verbindung | None = None) -> str:
    """Mit dem Zugangsschlüssel eines bestehenden Nutzers auf diesem Gerät anmelden,
    z. B. nach dem Abmelden oder auf einem zweiten Gerät. Liefert die Nutzer-ID.

    Der Server prüft den Schlüssel (GET /ich). Ist er unbekannt, antwortet er mit
    401, und auf dem Gerät wird nichts gespeichert. Die Daten holt danach der
    erste Abgleich: Ohne Stand ist es ein vollständiger Abgleich.
    """
    verbindung = verbindung or Verbindung(server_url, schluessel)
    antwort = verbindung.anfrage("GET", "/ich")
    db.anmelden(server_url, antwort["id"], schluessel)
    return antwort["id"]


def verbindung_fuer(db: LokaleDatenbank) -> Verbindung:
    """Verbindung mit der gespeicherten Server-Adresse und dem Token des Geräts."""
    return Verbindung(db.server_url(), db.token())


def _als_mitglieder(antwort: list[dict]) -> list[Mitglied]:
    return [Mitglied(m["id"], m["anzeigename"], m["ist_ersteller"]) for m in antwort]


def mitglieder(db: LokaleDatenbank, verbindung: Verbindung, sammlung_id: str) -> list[Mitglied]:
    """Mitglieder vom Server holen und als Namen für die Anzeige speichern."""
    liste = _als_mitglieder(verbindung.anfrage("GET", f"/sammlungen/{sammlung_id}/mitglieder"))
    db.mitglieder_speichern(sammlung_id, liste)
    return liste


def namen_aktualisieren(db: LokaleDatenbank, verbindung: Verbindung) -> None:
    """Nach dem Abgleich: Namen der Mitglieder aller eigenen Sammlungen aktualisieren.

    Eine Sammlung, die der Server noch nicht kennt (offline angelegt, noch nicht
    übertragen) oder nicht mehr (gerade entfernt), wird übergangen.
    """
    for sammlung in db.sammlungen():
        try:
            mitglieder(db, verbindung, sammlung.id)
        except ServerFehler as fehler:
            if fehler.status != 404:
                raise


def einladen(db: LokaleDatenbank, verbindung: Verbindung, sammlung_id: str, nutzer_id: str) -> list[Mitglied]:
    """Einen Nutzer über seine ID aufnehmen; er ist sofort Mitglied (FA-04)."""
    liste = _als_mitglieder(
        verbindung.anfrage("POST", f"/sammlungen/{sammlung_id}/mitglieder", {"nutzer_id": nutzer_id})
    )
    db.mitglieder_speichern(sammlung_id, liste)
    return liste


def mitglied_entfernen(db: LokaleDatenbank, verbindung: Verbindung, sammlung_id: str, nutzer_id: str) -> list[Mitglied]:
    """Ein anderes Mitglied entfernen; nur der Ersteller (FA-05)."""
    verbindung.anfrage("DELETE", f"/sammlungen/{sammlung_id}/mitglieder/{nutzer_id}")
    return mitglieder(db, verbindung, sammlung_id)


def _lokal_entfernen(db: LokaleDatenbank, sammlung_id: str) -> None:
    """Sammlung samt Daten und ausstehenden Operationen vom Gerät entfernen (NFA-03)."""
    with db.transaktion():
        db.protokoll_entfernen_fuer_sammlung(sammlung_id)
        db.sammlung_entfernen(sammlung_id)


def austreten(db: LokaleDatenbank, verbindung: Verbindung, sammlung_id: str) -> None:
    """Die eigene Mitgliedschaft beenden. Der Ersteller kann nicht austreten (409)."""
    verbindung.anfrage("DELETE", f"/sammlungen/{sammlung_id}/mitglieder/{db.nutzer_id()}")
    _lokal_entfernen(db, sammlung_id)


def sammlung_loeschen(db: LokaleDatenbank, verbindung: Verbindung, sammlung_id: str) -> None:
    """Die ganze Sammlung löschen; nur der Ersteller (403 sonst)."""
    verbindung.anfrage("DELETE", f"/sammlungen/{sammlung_id}")
    _lokal_entfernen(db, sammlung_id)
