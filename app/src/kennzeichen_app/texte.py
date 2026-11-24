"""Alles, was die App anzeigt, als reine Funktionen ohne Oberfläche.

So lässt sich die Darstellung mit pytest prüfen, ohne Toga zu starten. Die
Oberfläche (app.py) ruft nur diese Funktionen auf.

Hinweise aus dem iOS-Test: keine Emojis (erscheinen als "?"), lange Texte
selbst umbrechen (umbrechen), denn ein Label bricht auf iOS nicht von allein um.
"""

import textwrap
from datetime import datetime
from urllib.parse import urlsplit
from uuid import UUID

from kennzeichen_client.aktionen import EintragNichtGefunden, Erfasst, NichtAngemeldet, UngueltigeSammlung
from kennzeichen_client.kennzeichen import UngueltigesKennzeichen
from kennzeichen_client.modell import Eintrag, Mitglied, Sammlung
from kennzeichen_client.sync import Abgleich, ServerFehler, VerbindungsFehler
from kennzeichen_client.zuordnung import KeinePassendeSammlung


# Zeichen je Zeile, die auch auf einem schmalen iPhone (SE, 375 pt breit) neben
# den Rändern Platz haben; ausprobiert auf dem iPhone 17 Pro.
BREITE = 40


def umbrechen(text: str, breite: int = BREITE) -> str:
    """Text auf Zeilen von höchstens breite Zeichen verteilen. Vorhandene
    Zeilenumbrüche bleiben als Absätze erhalten."""
    return "\n".join(textwrap.fill(absatz, breite) if absatz else "" for absatz in text.split("\n"))


def zeit(zeitpunkt: datetime | None) -> str:
    """Zeitpunkt in Ortszeit, z. B. "12.11. 10:42"."""
    if zeitpunkt is None:
        return "nie"
    return zeitpunkt.astimezone().strftime("%d.%m. %H:%M")


def person(nutzer_id: str, eigene_id: str | None, namen: dict[str, str]) -> str:
    if nutzer_id == eigene_id:
        return "dir"
    return namen.get(nutzer_id, "einem Mitglied")


# --- Listen ----------------------------------------------------------------------

def sammlung_zeile(sammlung: Sammlung, anzahl: int) -> dict:
    """Zeile der Sammlungsliste (DetailedList)."""
    kennzeichen = "1 Kennzeichen" if anzahl == 1 else f"{anzahl} Kennzeichen"
    return {"title": sammlung.bezeichnung, "subtitle": f"Kriterium {sammlung.kriterium} · {kennzeichen}",
            "sammlung_id": sammlung.id}


def eintrag_zeile(eintrag: Eintrag, eigene_id: str | None, namen: dict[str, str]) -> dict:
    """Zeile der Eintragsliste: wer hat es zuerst gesehen (FA-11), wie viele insgesamt."""
    erste = eintrag.angezeigt
    untertitel = f"von {person(erste.erfasst_von, eigene_id, namen)} am {zeit(erste.erfasst_am)}"
    weitere = len(eintrag.gueltige) - 1
    if weitere > 0:
        untertitel += f" (+{weitere})"
    return {"title": eintrag.kennzeichen, "subtitle": untertitel, "kennzeichen": eintrag.kennzeichen}


def gefiltert(eintraege: list[Eintrag], suche: str) -> list[Eintrag]:
    """Einträge, deren Kennzeichen den Suchtext enthält (ohne Groß/klein, Bindestrich wie Leerzeichen)."""
    muster = " ".join(suche.upper().replace("-", " ").split())
    return [e for e in eintraege if muster in e.kennzeichen]


def leer_hinweis(gesamt: int, treffer: int) -> str:
    """Hinweis unter der Eintragsliste, wenn sie leer ist."""
    if gesamt == 0:
        return "Noch keine Kennzeichen in dieser Sammlung."
    if treffer == 0:
        return "Kein Kennzeichen passt zur Suche."
    return ""


def mitglied_zeile(mitglied: Mitglied, eigene_id: str | None) -> dict:
    """Zeile der Mitgliederliste."""
    name = mitglied.anzeigename + (" (du)" if mitglied.id == eigene_id else "")
    rolle = "Ersteller" if mitglied.ist_ersteller else "Mitglied"
    return {"title": name, "subtitle": rolle, "nutzer_id": mitglied.id}


# --- Eingaben prüfen ---------------------------------------------------------------

def nutzer_id(eingabe: str) -> str | None:
    """Eingegebene Nutzer-ID in Normalform, oder None, wenn es keine UUID ist."""
    try:
        return str(UUID(eingabe.strip()))
    except ValueError:
        return None


def server_url(eingabe: str) -> str | None:
    """Server-Adresse ohne Schrägstrich am Ende, oder None, wenn sie unbrauchbar ist."""
    url = eingabe.strip().rstrip("/")
    teile = urlsplit(url)
    if teile.scheme not in ("http", "https") or not teile.netloc:
        return None
    return url


# --- Meldungen ---------------------------------------------------------------------

def erfasst_meldung(kennzeichen: str, ergebnisse: list[Erfasst], sammlungen: dict[str, Sammlung]) -> str:
    """Rückmeldung nach dem Erfassen, je Sammlung neu oder schon vorhanden."""
    neu = [sammlungen[e.eintrag.sammlung_id].bezeichnung for e in ergebnisse if e.neu]
    schon = [sammlungen[e.eintrag.sammlung_id].bezeichnung for e in ergebnisse if not e.neu]
    teile = []
    if neu:
        teile.append("erfasst in " + ", ".join(neu))
    if schon:
        teile.append("schon von dir erfasst in " + ", ".join(schon))
    return f"{kennzeichen}: " + "; ".join(teile)


def geloescht_meldung(kennzeichen: str, sammlung: Sammlung) -> str:
    """Rückmeldung nach dem Löschen; betont, dass nur diese Sammlung betroffen ist (FA-09)."""
    return f"{kennzeichen} gelöscht (nur in {sammlung.bezeichnung})."


GRUENDE = {
    "kein_zugriff": "kein Zugriff mehr auf die Sammlung",
    "schon_erfasst": "schon von dir erfasst (anderes Gerät)",
    "zu_alt": "zu alt (länger als 30 Tage offline)",
    "ungueltig": "ungültig",
    "id_vergeben": "Kennung schon vergeben",
}


def abgleich_meldung(abgleich: Abgleich) -> str:
    """Kurze Zusammenfassung nach dem Abgleich."""
    teile = [f"Abgeglichen: {abgleich.push.angenommen} gesendet"]
    if abgleich.push.abgelehnt:
        gruende = sorted({GRUENDE.get(g, g) for _, g in abgleich.push.abgelehnt})
        teile.append(f"{len(abgleich.push.abgelehnt)} abgelehnt ({', '.join(gruende)})")
    if abgleich.pull.sammlungen_neu:
        teile.append(f"{len(abgleich.pull.sammlungen_neu)} neue Sammlung(en)")
    if abgleich.pull.sammlungen_weg:
        teile.append(f"{len(abgleich.pull.sammlungen_weg)} Sammlung(en) entfernt")
    return ",\n".join(teile)


def status(ausstehend: int, stand: datetime | None, offline: bool = False) -> str:
    """Statuszeile auf der Startseite (FA-13)."""
    if ausstehend == 0:
        teil = "Alles abgeglichen"
    elif ausstehend == 1:
        teil = "1 Änderung ausstehend"
    else:
        teil = f"{ausstehend} Änderungen ausstehend"
    zusatz = "offline" if offline else f"zuletzt {zeit(stand)}"
    return f"{teil} · {zusatz}"


def fehler(f: Exception) -> str:
    """Verständlicher Text für einen Fehler. Nennt bewusst kein Kennzeichen (NFA-06)."""
    if isinstance(f, KeinePassendeSammlung):
        return "Keine passende eigene Sammlung.\nLege zuerst eine Sammlung mit diesem Kriterium an."  # FA-08
    if isinstance(f, UngueltigesKennzeichen):
        return "Ungültiges Kennzeichen.\nBeispiel: D AB 1234"
    if isinstance(f, UngueltigeSammlung):
        return "Kriterium: 1-2 Buchstaben, Bezeichnung: 1-100 Zeichen."
    if isinstance(f, EintragNichtGefunden):
        return "Das Kennzeichen ist nicht (mehr) in der Sammlung."
    if isinstance(f, NichtAngemeldet):
        return "Bitte zuerst anmelden."
    if isinstance(f, VerbindungsFehler):
        return "Server nicht erreichbar.\nWLAN und Server-Adresse prüfen."
    if isinstance(f, ServerFehler):
        if f.status == 401:
            return "Anmeldung ungültig (Server kennt das Gerät nicht).\nIm Profil abmelden und neu registrieren."
        if f.status == 404:
            return "Nicht gefunden. Ist die Sammlung schon abgeglichen, und stimmt die Nutzer-ID?"
        if f.status == 403:
            return "Nur der Ersteller der Sammlung darf das."
        if f.status == 409:
            return f.meldung or "Konflikt mit dem Stand auf dem Server."
        if f.status == 422:
            return "Ungültige Eingabe."
        return f"Fehler auf dem Server ({f.status})."
    return f"Unerwarteter Fehler: {type(f).__name__}"


NOCH_NICHT_ABGEGLICHEN = "Die Sammlung ist noch nicht auf dem Server.\nBitte zuerst abgleichen."
NICHT_MEHR_VERFUEGBAR = "Die Sammlung ist auf diesem Gerät nicht mehr vorhanden."


# --- Automatischer Abgleich ---------------------------------------------------------

def wichtig(abgleich: Abgleich) -> bool:
    """Soll sich der automatische Abgleich melden? Nur, wenn der Nutzer etwas
    wissen muss: abgelehnte Änderungen, neue oder weggefallene Sammlungen."""
    return bool(abgleich.push.abgelehnt or abgleich.pull.sammlungen_neu or abgleich.pull.sammlungen_weg)


def veraendert(abgleich: Abgleich) -> bool:
    """Hat der Abgleich etwas auf dem Gerät verändert, sodass die Ansicht neu
    gefüllt werden muss?"""
    return bool(abgleich.push.angenommen or abgleich.pull.eintraege or abgleich.pull.aufgeraeumt
                or wichtig(abgleich))


# --- Anmeldung mit Zugangsschlüssel --------------------------------------------------

SCHLUESSEL_HINWEIS = ("Mit diesem Schlüssel meldest du dich nach dem Abmelden oder auf einem zweiten Gerät "
                      "wieder an. Wer ihn kennt, kann dein Konto nutzen: sicher aufbewahren, z. B. im "
                      "Passwortmanager. Lange drücken, um ihn zu kopieren.")


def anmelde_fehler(f: Exception) -> str:
    """Fehler beim Anmelden mit Schlüssel. 401 heißt hier: Schlüssel unbekannt,
    nicht wie sonst "Anmeldung auf dem Gerät ungültig"."""
    if isinstance(f, ServerFehler) and f.status == 401:
        return "Zugangsschlüssel unbekannt. Stimmen Schlüssel und Server-Adresse?"
    return fehler(f)
