"""Ablage der lokalen Datenbank (NFA-05/06). Die iOS-Aufrufe werden durch
Attrappen ersetzt; ob iOS sie wirklich umsetzt, zeigt das Profil auf dem iPhone."""

import sys

from kennzeichen_app import schutz


def test_eigener_ordner(tmp_path):
    pfad = schutz.datenbank_pfad(tmp_path)

    assert pfad == tmp_path / "daten" / "kennzeichen.sqlite"
    assert pfad.parent.is_dir()


def test_alte_datenbank_wird_verschoben(tmp_path):
    (tmp_path / "kennzeichen.sqlite").write_bytes(b"alt")

    pfad = schutz.datenbank_pfad(tmp_path)

    assert pfad.read_bytes() == b"alt"
    assert not (tmp_path / "kennzeichen.sqlite").exists()


def test_vorhandene_neue_datenbank_wird_nicht_ueberschrieben(tmp_path):
    (tmp_path / "daten").mkdir()
    (tmp_path / "daten" / "kennzeichen.sqlite").write_bytes(b"neu")
    (tmp_path / "kennzeichen.sqlite").write_bytes(b"alt")

    assert schutz.datenbank_pfad(tmp_path).read_bytes() == b"neu"


def test_ausserhalb_von_ios_kein_status(tmp_path):
    assert schutz.schutzstatus(schutz.datenbank_pfad(tmp_path)) is None


class Attrappe:
    """Steht für NSURL/NSFileManager und merkt sich die Aufrufe."""

    def __init__(self, aufrufe):
        self.aufrufe = aufrufe
        self.defaultManager = self

    def fileURLWithPath_(self, pfad):
        return URL(self.aufrufe, pfad)

    def setAttributes_ofItemAtPath_error_(self, attribute, pfad, fehler):
        self.aufrufe.append(("schutzklasse", pfad, attribute))
        return True


class URL:
    def __init__(self, aufrufe, pfad):
        self.aufrufe, self.pfad = aufrufe, pfad

    def setResourceValue_forKey_error_(self, wert, schluessel, fehler):
        self.aufrufe.append(("backup", self.pfad, schluessel, wert))
        return True


class Konstante:
    """Wie rubicons ObjCStrInstance: hat einen Text, ist aber nicht hashbar."""

    __hash__ = None

    def __init__(self, text):
        self.text = text

    def __str__(self):
        return self.text

    def __eq__(self, anderer):
        return str(anderer) == self.text


def ios_attrappen(monkeypatch, aufrufe, setzen_klappt=True):
    attrappe = Attrappe(aufrufe)
    if not setzen_klappt:
        def scheitert(*args):
            raise TypeError("unhashable type")
        attrappe.setAttributes_ofItemAtPath_error_ = scheitert
    monkeypatch.setattr(sys, "platform", "ios")
    monkeypatch.setattr(schutz, "_foundation", lambda: {
        "NSURL": attrappe, "NSFileManager": attrappe, "ns": lambda x: x, "py": lambda x: x,
        "backup_key": Konstante("NSURLIsExcludedFromBackupKey"), "schutz_key": Konstante("NSFileProtectionKey"),
        "complete": Konstante("NSFileProtectionComplete"),
    })


def test_auf_ios_ordner_und_dateien_geschuetzt(tmp_path, monkeypatch):
    aufrufe = []
    ios_attrappen(monkeypatch, aufrufe)
    (tmp_path / "kennzeichen.sqlite").write_bytes(b"alt")     # vom alten Ort

    pfad = schutz.datenbank_pfad(tmp_path)

    ordner = str(pfad.parent)
    assert ("backup", ordner, "NSURLIsExcludedFromBackupKey", True) in aufrufe
    klasse = {"NSFileProtectionKey": "NSFileProtectionComplete"}
    assert ("schutzklasse", ordner, klasse) in aufrufe
    assert ("schutzklasse", str(pfad), klasse) in aufrufe          # auch die verschobene Datei


def test_scheitert_der_schutz_startet_die_app_trotzdem(tmp_path, monkeypatch):
    ios_attrappen(monkeypatch, [], setzen_klappt=False)

    pfad = schutz.datenbank_pfad(tmp_path)          # keine Ausnahme

    assert pfad.parent.is_dir()
