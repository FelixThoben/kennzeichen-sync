"""Schutz der lokalen Datenbank auf dem Gerät (NFA-05, NFA-06).

Die Datenbank liegt in einem eigenen Ordner "daten" im Datenordner der App.
Auf iOS ist dieser Ordner app-privat (Sandbox); andere Apps und die Dateien-App
sehen ihn nicht, solange die Dateifreigabe nicht eingeschaltet ist. Zwei Dinge
regelt iOS aber nicht von selbst:

1. Backup (NFA-06): Der Datenordner wird standardmäßig in iCloud- und
   Mac-Backups übernommen. Der Ordner "daten" wird deshalb vom Backup
   ausgeschlossen (NSURLIsExcludedFromBackupKey). Das gilt für alles darin,
   auch für die Journal-Datei, die SQLite während einer Transaktion anlegt.
2. Verschlüsselung (NFA-05): iOS verschlüsselt jede Datei mit einem Schlüssel
   ihrer Schutzklasse. Standard ist "bis zur ersten Entsperrung nach dem
   Neustart"; danach bleibt die Datei auch bei gesperrtem Gerät lesbar. Hier
   wird die strengste Klasse gesetzt (NSFileProtectionComplete): Die Datei ist
   nur lesbar, solange das Gerät entsperrt ist. Gesetzt wird sie für den Ordner
   (neue Dateien wie das SQLite-Journal erben sie seit iOS 17) und bei jedem
   Start zusätzlich für alle vorhandenen Dateien. Wirksam ist der Schutz nur,
   wenn das Gerät einen Code hat, denn der Schlüssel wird daraus abgeleitet.

Die Aufrufe gehen über rubicon-objc an die iOS-Klassen NSURL und NSFileManager.
Auf anderen Plattformen (Tests mit toga_dummy) gibt es nur den Ordner.
"""

import sys
from pathlib import Path

ORDNER = "daten"
DATEI = "kennzeichen.sqlite"


def datenbank_pfad(datenordner: Path) -> Path:
    """Ordner anlegen, auf iOS schützen und den Pfad der Datenbank liefern.

    Eine Datenbank vom alten Ort (direkt im Datenordner, bis 23.11.) wird in den
    geschützten Ordner verschoben, damit vorhandene Daten erhalten bleiben.
    """
    ordner = datenordner / ORDNER
    ordner.mkdir(parents=True, exist_ok=True)
    pfad = ordner / DATEI
    alt = datenordner / DATEI
    if alt.exists() and not pfad.exists():
        alt.rename(pfad)
    if sys.platform == "ios":
        # Scheitert der Schutz, startet die App trotzdem; das Profil zeigt dann,
        # dass die Daten nicht geschützt sind (schutzstatus), statt dass die App
        # gar nicht mehr aufgeht.
        try:
            _schuetzen(ordner)
            for datei in ordner.iterdir():   # auch vorhandene Dateien in die Schutzklasse
                _schutzklasse_setzen(datei)
        except Exception as f:
            print(f"Lokale Daten nicht geschützt: {type(f).__name__}: {f}")
    return pfad


def schutzstatus(pfad: Path) -> str | None:
    """Für das Profil: Ist die Datenbank wirklich geschützt? None außerhalb von iOS."""
    if sys.platform != "ios":
        return None
    try:
        backup, klasse = _ios_status(pfad)
    except Exception as f:
        return f"Lokale Daten: Schutz nicht prüfbar ({type(f).__name__})"
    teile = ["kein Backup" if backup else "WIRD GESICHERT (Backup)",
             "nur entsperrt lesbar" if klasse == "NSFileProtectionComplete" else f"Schutzklasse {klasse}"]
    return "Lokale Daten: " + ", ".join(teile)


# --- iOS -------------------------------------------------------------------------

def _foundation():
    from rubicon.objc import ObjCClass, ns_from_py, objc_const, py_from_ns
    from rubicon.objc.runtime import load_library

    foundation = load_library("Foundation")
    return {
        "NSURL": ObjCClass("NSURL"),
        "NSFileManager": ObjCClass("NSFileManager"),
        "ns": ns_from_py,
        "py": py_from_ns,
        "backup_key": objc_const(foundation, "NSURLIsExcludedFromBackupKey"),
        "schutz_key": objc_const(foundation, "NSFileProtectionKey"),
        "complete": objc_const(foundation, "NSFileProtectionComplete"),
    }


def _schutzklasse_setzen(pfad: Path) -> None:
    f = _foundation()
    # Schlüssel als Python-Text: Die iOS-Konstante selbst (ObjCStrInstance) ist
    # nicht hashbar und kann kein Python-Dictionary-Schlüssel sein (Befund auf
    # dem iPhone, 23.11.). Ihr Inhalt ist der Text "NSFileProtectionKey".
    ok = f["NSFileManager"].defaultManager.setAttributes_ofItemAtPath_error_(
        f["ns"]({str(f["schutz_key"]): f["complete"]}), str(pfad), None
    )
    if not ok:
        print(f"Schutzklasse nicht gesetzt: {pfad.name}")   # Dateiname, kein Inhalt (NFA-06)


def _schuetzen(ordner: Path) -> None:
    f = _foundation()
    url = f["NSURL"].fileURLWithPath_(str(ordner))
    if not url.setResourceValue_forKey_error_(f["ns"](True), f["backup_key"], None):
        print("Ordner konnte nicht vom Backup ausgeschlossen werden")
    _schutzklasse_setzen(ordner)


def _ios_status(pfad: Path) -> tuple[bool, str]:
    f = _foundation()
    url = f["NSURL"].fileURLWithPath_(str(pfad.parent))
    werte = url.resourceValuesForKeys_error_(f["ns"]([f["backup_key"]]), None)
    backup = werte is not None and bool(f["py"](werte.objectForKey_(f["backup_key"])))
    attribute = f["NSFileManager"].defaultManager.attributesOfItemAtPath_error_(str(pfad), None)
    klasse = str(attribute.objectForKey_(f["schutz_key"])) if attribute is not None else "unbekannt"
    return backup, klasse
