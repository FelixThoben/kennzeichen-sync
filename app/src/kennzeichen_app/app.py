"""Kennzeichen-App (BeeWare/Toga): Oberfläche über dem Client-Paket.

Die Logik steckt vollständig in kennzeichen_client (lokale Datenbank, Aktionen,
Abgleich, Verwaltung). Diese Datei baut nur die Ansichten und ruft das Paket auf;
was angezeigt wird, formatiert texte.py.

Ansichten: Anmeldung, Startseite, Neue Sammlung, Sammlung, Mitglieder, Profil.
Eine Ansicht wird gezeigt, indem der Inhalt des Hauptfensters ersetzt wird.
Jede Ansicht hinterlegt in self.aktualisieren, wie sie sich nach einem Abgleich
neu füllt.

Abgleich (Abschnitt 4.3.2) automatisch im Hintergrund: beim Start, kurz nach
jeder Änderung auf dem Gerät, wenn die App wieder in den Vordergrund kommt, und
sonst alle 60 Sekunden (hintergrund_abgleich). Ohne Verbindung scheitert er
still; die Statuszeile zeigt dann "offline", und der nächste Versuch folgt von
selbst. Per Knopf oder Herunterziehen lässt er sich zusätzlich sofort starten.

Netzwerkaufrufe blockieren und laufen deshalb mit asyncio.to_thread in einem
Hintergrund-Thread. Eine SQLite-Verbindung darf nur in dem Thread benutzt
werden, der sie geöffnet hat; der Hintergrund-Thread öffnet deshalb seine
eigene Verbindung zur selben Datei (im_hintergrund).
"""

import asyncio

import toga
from toga.style.pack import CENTER, COLUMN, ROW, Pack

from kennzeichen_app import schutz, texte
from kennzeichen_client import aktionen, sync, verwaltung
from kennzeichen_client.lokale_db import LokaleDatenbank

# Rand: oben, rechts, unten, links. Seitlich und unten mehr Platz, weil die
# Ecken des iPhone-Displays abgerundet sind und unten der Home-Balken liegt.
ABSTAND = Pack(direction=COLUMN, margin=(12, 24, 28, 24), gap=8)
ZEILE = Pack(direction=ROW, gap=6, align_items=CENTER)   # Knopf und Text auf einer Höhe
UEBERSCHRIFT = Pack(font_weight="bold", font_size=16)
UEBERSCHRIFT_BREIT = Pack(font_weight="bold", font_size=16, flex=1)
BREIT = Pack(flex=1)

ABGLEICH_ALLE = 60   # Sekunden zwischen zwei automatischen Abgleichen
BUENDELN = 1         # Sekunden Wartezeit nach einer Änderung, damit mehrere
                     # schnell hintereinander erfasste Kennzeichen zusammen gehen


def abgleichen_und_namen(db: LokaleDatenbank) -> sync.Abgleich:
    """Im Hintergrund: abgleichen, danach die Namen der Mitglieder aktualisieren."""
    verbindung = verwaltung.verbindung_fuer(db)
    ergebnis = sync.abgleichen(db, verbindung)
    verwaltung.namen_aktualisieren(db, verbindung)
    return ergebnis


def noch_nicht_abgeglichen(db: LokaleDatenbank, sammlung_id: str) -> bool:
    """Offline angelegt und noch nicht übertragen: Der Server kennt die Sammlung
    noch nicht, Mitglieder lassen sich also noch nicht verwalten."""
    return any(op.art == "sammlung_anlegen" and op.sammlung_id == sammlung_id
               for op in db.ausstehende_operationen())


def rot_markieren(liste: toga.DetailedList, *namen: str) -> None:
    """Wisch-Aktionen mit deutschem Namen rot darstellen.

    Toga-iOS färbt die Wisch-Aktion nur bei den englischen Namen "Delete" und
    "Remove" rot (DESTRUCTIVE_NAMES). Andere Plattformen haben die Liste nicht.
    """
    destruktiv = getattr(type(liste._impl), "DESTRUCTIVE_NAMES", None)
    if destruktiv is not None:
        destruktiv.update(namen)


class Text(toga.Label):
    """Label, das lange Texte selbst umbricht.

    Toga legt ein Label auf iOS einzeilig an; ein zu langer Text läuft über den
    Bildschirmrand hinaus (Befund auf dem iPhone, 16.11.). Text bricht deshalb
    beim Setzen um, auch bei Meldungen, die erst später zugewiesen werden.
    """

    def __init__(self, text: str = "", breite: int = texte.BREITE, **kwargs):
        self.breite = breite
        super().__init__(text, **kwargs)

    @property
    def text(self) -> str:
        return toga.Label.text.fget(self)

    @text.setter
    def text(self, wert) -> None:
        toga.Label.text.fset(self, texte.umbrechen(str(wert or ""), self.breite))


class KennzeichenApp(toga.App):
    def startup(self):
        # Briefcase liefert je Plattform einen beschreibbaren Datenordner; auf iOS
        # liegt er app-privat in der Sandbox und übersteht Neustarts. Die Datenbank
        # kommt dort in einen Unterordner ohne Backup und mit der strengsten
        # Schutzklasse (schutz.py, NFA-05/06).
        self.db_pfad = schutz.datenbank_pfad(self.paths.data)
        self.db = LokaleDatenbank(self.db_pfad)
        self.offline = False
        self.gleicht_ab = False
        self.aktualisieren = lambda: None
        self.anlass = asyncio.Event()       # gesetzt = bald abgleichen
        self.meldung = Text("")       # Platzhalter, bis eine Ansicht eigene setzt
        self.status = Text("")

        # Kommt die App wieder in den Vordergrund, gleich abgleichen.
        self.main_window = toga.MainWindow(
            title=self.formal_name, on_gain_focus=lambda fenster, **kw: self.anstossen()
        )
        if self.db.token():
            self.startseite_zeigen()
        else:
            self.anmeldung_zeigen()
        self.main_window.show()

    # --- Automatischer Abgleich ---------------------------------------------------

    async def on_running(self):
        """Startet, sobald die Ereignisschleife der App läuft."""
        await self.hintergrund_abgleich()

    async def hintergrund_abgleich(self):
        """Endlosschleife: abgleichen, dann auf den nächsten Anlass warten."""
        while True:
            try:
                if self.db.token():          # erst nach der Registrierung
                    await self.abgleichen(None, automatisch=True)
            except Exception as f:           # die Schleife darf nie enden
                print(f"Automatischer Abgleich: {f!r}")
            await self.auf_anlass_warten()

    async def auf_anlass_warten(self):
        """Wartet höchstens ABGLEICH_ALLE Sekunden, bei einer Änderung kürzer."""
        try:
            await asyncio.wait_for(self.anlass.wait(), timeout=ABGLEICH_ALLE)
        except TimeoutError:
            pass
        else:
            await asyncio.sleep(BUENDELN)
        self.anlass.clear()

    def anstossen(self):
        """Nach einer Änderung auf dem Gerät: bald abgleichen. Ist gerade ein
        Abgleich unterwegs, folgt direkt danach ein weiterer."""
        self.anlass.set()

    # --- Hilfen ------------------------------------------------------------------

    async def im_hintergrund(self, funktion, *args):
        """funktion(db, *args) in einem Hintergrund-Thread mit eigener Verbindung."""

        def arbeit():
            db = LokaleDatenbank(self.db_pfad)
            try:
                return funktion(db, *args)
            finally:
                db.schliessen()

        return await asyncio.to_thread(arbeit)

    async def verwalten(self, funktion, *args):
        """Eine Funktion aus verwaltung mit Verbindung im Hintergrund ausführen."""

        def mit_verbindung(db, *weitere):
            return funktion(db, verwaltung.verbindung_fuer(db), *weitere)

        return await self.im_hintergrund(mit_verbindung, *args)

    async def bestaetigen(self, titel: str, frage: str) -> bool:
        """Rückfrage vor Aktionen, die sich nicht rückgängig machen lassen."""
        return await self.main_window.dialog(toga.ConfirmDialog(titel, frage))

    def sammlung(self, sammlung_id: str):
        """Die Sammlung aus der lokalen Datenbank, oder None, wenn sie weg ist."""
        return next((s for s in self.db.sammlungen() if s.id == sammlung_id), None)

    def ansicht(self, *kinder, aktualisieren=lambda: None):
        """Neue Ansicht ins Hauptfenster setzen."""
        self.aktualisieren = aktualisieren
        self.main_window.content = toga.Box(style=ABSTAND, children=list(kinder))

    def kopfzeile(self, titel: str, zurueck) -> toga.Box:
        """Zurück-Knopf und Überschrift einer Unteransicht."""
        self.titel = Text(titel, breite=26, style=UEBERSCHRIFT_BREIT)   # neben dem Zurück-Knopf
        return toga.Box(style=ZEILE, children=[toga.Button("Zurück", on_press=lambda w: zurueck()), self.titel])

    # --- Anmeldung ---------------------------------------------------------------

    def anmeldung_zeigen(self):
        self.server_eingabe = toga.TextInput(placeholder="Server, z. B. http://192.168.0.10:8000")
        self.name_eingabe = toga.TextInput(placeholder="Anzeigename (für andere Mitglieder sichtbar)")
        self.schluessel_eingabe = toga.TextInput(placeholder="Zugangsschlüssel aus dem Profil")
        self.anmeldung_meldung = Text("")
        self.registrieren_knopf = toga.Button("Registrieren", on_press=self.registrieren)
        self.anmelden_knopf = toga.Button("Mit Schlüssel anmelden", on_press=self.anmelden)
        self.ansicht(
            Text("Willkommen", style=UEBERSCHRIFT),
            Text("Einmalig registrieren. Gespeichert werden nur der Anzeigename und ein Zugangsschlüssel."),
            self.server_eingabe,
            self.name_eingabe,
            self.registrieren_knopf,
            Text("Schon ein Konto, z. B. nach dem Abmelden oder auf einem zweiten Gerät?"),
            self.schluessel_eingabe,
            self.anmelden_knopf,
            self.anmeldung_meldung,
        )

    async def anmelden(self, widget):
        """Mit dem Zugangsschlüssel eines bestehenden Kontos anmelden."""
        server = texte.server_url(self.server_eingabe.value)
        schluessel = self.schluessel_eingabe.value.strip()
        if not server or not schluessel:
            self.anmeldung_meldung.text = "Bitte Server (mit http://) und Zugangsschlüssel angeben."
            return
        self.anmelden_knopf.enabled = False
        self.anmeldung_meldung.text = "Melde an ..."
        try:
            await self.im_hintergrund(verwaltung.anmelden, server, schluessel)
        except Exception as f:
            self.anmeldung_meldung.text = texte.anmelde_fehler(f)
            self.anmelden_knopf.enabled = True
            return
        self.startseite_zeigen()
        await self.abgleichen(None)   # erster Abgleich ohne Stand: holt alle Daten

    async def registrieren(self, widget):
        server = texte.server_url(self.server_eingabe.value)
        name = self.name_eingabe.value.strip()
        if not server or not name:
            self.anmeldung_meldung.text = "Bitte Server (mit http://) und Anzeigename angeben."
            return
        self.registrieren_knopf.enabled = False
        self.anmeldung_meldung.text = "Registriere ..."
        try:
            await self.im_hintergrund(verwaltung.registrieren, server, name)
        except Exception as f:
            self.anmeldung_meldung.text = texte.fehler(f)
            self.registrieren_knopf.enabled = True
            return
        self.startseite_zeigen()
        await self.abgleichen(None)

    # --- Startseite --------------------------------------------------------------

    def startseite_zeigen(self):
        self.erfassen_eingabe = toga.TextInput(
            placeholder="Kennzeichen, z. B. D AB 1234", on_confirm=self.erfassen, style=BREIT
        )
        self.meldung = Text("")
        # toga.Table gibt es auf iOS nicht; DetailedList ist die native Liste.
        # Herunterziehen startet einen Abgleich.
        self.sammlungen_liste = toga.DetailedList(
            on_select=self.sammlung_gewaehlt, on_refresh=self.abgleichen, style=BREIT
        )
        self.abgleichen_knopf = toga.Button("Abgleichen", on_press=self.abgleichen, style=BREIT)
        self.status = Text("")
        self.ansicht(
            toga.Box(style=ZEILE, children=[
                self.erfassen_eingabe, toga.Button("Erfassen", on_press=self.erfassen)
            ]),
            self.meldung,
            toga.Box(style=ZEILE, children=[
                Text("Meine Sammlungen", style=UEBERSCHRIFT_BREIT),
                toga.Button("Profil", on_press=lambda w: self.profil_zeigen()),
            ]),
            self.sammlungen_liste,
            toga.Box(style=ZEILE, children=[
                toga.Button("Neue Sammlung", on_press=lambda w: self.neue_sammlung_zeigen(), style=BREIT),
                self.abgleichen_knopf,
            ]),
            self.status,
            aktualisieren=self.startseite_aktualisieren,
        )
        self.startseite_aktualisieren()

    def startseite_aktualisieren(self):
        self.sammlungen_liste.data = [
            texte.sammlung_zeile(s, len(self.db.eintraege(s.id))) for s in self.db.sammlungen()
        ]
        self.status_aktualisieren()

    def status_aktualisieren(self):
        self.status.text = texte.status(self.db.anzahl_ausstehend(), self.db.stand(), self.offline)

    def erfassen(self, widget):
        eingabe = self.erfassen_eingabe.value.strip()
        if not eingabe:
            return
        try:
            ergebnisse = aktionen.erfassen(self.db, eingabe)
        except Exception as f:
            self.meldung.text = texte.fehler(f)
            return
        sammlungen = {s.id: s for s in self.db.sammlungen()}
        self.meldung.text = texte.erfasst_meldung(ergebnisse[0].eintrag.kennzeichen, ergebnisse, sammlungen)
        self.erfassen_eingabe.value = ""
        self.startseite_aktualisieren()
        self.anstossen()

    async def abgleichen(self, widget, automatisch: bool = False):
        """Abgleich per Knopf, Herunterziehen oder automatisch; danach füllt sich
        die gerade sichtbare Ansicht neu (self.aktualisieren).

        Der automatische Abgleich ist leise: Er meldet sich nur, wenn etwas
        Wichtiges passiert ist (abgelehnte Änderungen, Sammlungen dazu oder weg,
        Fehler außer fehlender Verbindung). So überschreibt er z. B. nicht die
        Rückmeldung zum gerade erfassten Kennzeichen.
        """
        if self.gleicht_ab:
            return
        self.gleicht_ab = True
        knopf = getattr(self, "abgleichen_knopf", None)
        if knopf is not None:
            knopf.enabled = False
        self.status.text = "Gleiche ab ..."
        ergebnis = None
        try:
            ergebnis = await self.im_hintergrund(abgleichen_und_namen)
        except Exception as f:
            self.offline = isinstance(f, sync.VerbindungsFehler)
            if not (automatisch and self.offline):
                self.meldung.text = texte.fehler(f)
        else:
            self.offline = False
            if not automatisch:
                self.meldung.text = texte.abgleich_meldung(ergebnis)
            elif texte.wichtig(ergebnis):
                self.meldung.text = texte.abgleich_meldung(ergebnis)
        finally:
            self.gleicht_ab = False
            if knopf is not None:
                knopf.enabled = True
        if automatisch and (ergebnis is None or not texte.veraendert(ergebnis)):
            # Nichts Neues: nur die Statuszeile, die Liste bleibt, wie sie ist
            # (kein Springen der Liste beim Lesen).
            self.status_aktualisieren()
        else:
            self.aktualisieren()

    def sammlung_gewaehlt(self, widget):
        zeile = widget.selection
        if zeile is not None:
            self.sammlung_zeigen(zeile.sammlung_id)

    # --- Neue Sammlung (offline möglich) -------------------------------------------

    def neue_sammlung_zeigen(self):
        self.kriterium_eingabe = toga.TextInput(placeholder="Kriterium, 1-2 Buchstaben, z. B. AB")
        self.bezeichnung_eingabe = toga.TextInput(placeholder="Bezeichnung, z. B. Familie")
        self.neu_meldung = Text("")
        self.ansicht(
            Text("Neue Sammlung", style=UEBERSCHRIFT),
            Text("Gesammelt werden Kennzeichen, deren mittlerer Teil dem Kriterium entspricht."),
            self.kriterium_eingabe,
            self.bezeichnung_eingabe,
            toga.Box(style=ZEILE, children=[
                toga.Button("Abbrechen", on_press=lambda w: self.startseite_zeigen(), style=BREIT),
                toga.Button("Anlegen", on_press=self.sammlung_anlegen, style=BREIT),
            ]),
            self.neu_meldung,
        )

    def sammlung_anlegen(self, widget):
        try:
            aktionen.sammlung_anlegen(self.db, self.kriterium_eingabe.value, self.bezeichnung_eingabe.value)
        except Exception as f:
            self.neu_meldung.text = texte.fehler(f)
            return
        self.startseite_zeigen()
        self.anstossen()

    # --- Sammlung: Einträge, Suche, Löschen ------------------------------------------

    def sammlung_zeigen(self, sammlung_id: str):
        self.sammlung_id = sammlung_id
        self.suche = toga.TextInput(placeholder="Suchen, z. B. AB 12", on_change=lambda w: self.sammlung_aktualisieren())
        self.untertitel = Text("")
        # Nach links wischen -> Löschen (FA-09); Herunterziehen -> Abgleich.
        self.eintraege_liste = toga.DetailedList(
            primary_action="Löschen", on_primary_action=self.eintrag_loeschen,
            on_refresh=self.abgleichen, style=BREIT,
        )
        rot_markieren(self.eintraege_liste, "Löschen")
        self.leer = Text("")
        self.meldung = Text("")
        self.status = Text("")
        self.ansicht(
            self.kopfzeile("", self.startseite_zeigen),
            self.untertitel,
            self.suche,
            self.eintraege_liste,
            self.leer,
            self.meldung,
            toga.Button("Mitglieder", on_press=self.mitglieder_zeigen),
            self.status,
            aktualisieren=self.sammlung_aktualisieren,
        )
        self.sammlung_aktualisieren()

    def sammlung_aktualisieren(self):
        sammlung = self.sammlung(self.sammlung_id)
        if sammlung is None:
            # z. B. beim Abgleich entfernt worden oder vom Ersteller gelöscht
            self.startseite_zeigen()
            self.meldung.text = texte.NICHT_MEHR_VERFUEGBAR
            return
        alle = self.db.eintraege(sammlung.id)
        treffer = texte.gefiltert(alle, self.suche.value)
        eigene_id, namen = self.db.nutzer_id(), self.db.namen()
        self.titel.text = sammlung.bezeichnung
        self.untertitel.text = texte.sammlung_zeile(sammlung, len(alle))["subtitle"]
        self.eintraege_liste.data = [texte.eintrag_zeile(e, eigene_id, namen) for e in treffer]
        self.leer.text = texte.leer_hinweis(len(alle), len(treffer))
        self.status_aktualisieren()

    def eintrag_loeschen(self, widget, row, **kwargs):
        """Löschen wirkt sofort lokal und geht beim nächsten Abgleich an den Server."""
        sammlung = self.sammlung(self.sammlung_id)
        try:
            aktionen.loeschen(self.db, self.sammlung_id, row.kennzeichen)
        except Exception as f:
            self.meldung.text = texte.fehler(f)
        else:
            self.meldung.text = texte.geloescht_meldung(row.kennzeichen, sammlung)
            self.anstossen()
        self.sammlung_aktualisieren()

    # --- Mitglieder: einladen, entfernen, austreten, löschen -----------------------------

    async def mitglieder_zeigen(self, widget):
        sammlung = self.sammlung(self.sammlung_id)
        self.ist_ersteller = sammlung.erstellt_von == self.db.nutzer_id()
        # Nur der Ersteller darf andere entfernen; für alle anderen gibt es
        # keine Wisch-Aktion (ohne Handler blendet Toga sie aus).
        self.mitglieder_liste = toga.DetailedList(
            primary_action="Entfernen",
            on_primary_action=self.mitglied_entfernen if self.ist_ersteller else None,
            style=BREIT,
        )
        rot_markieren(self.mitglieder_liste, "Entfernen")
        self.einladen_eingabe = toga.TextInput(placeholder="Nutzer-ID der Person (aus ihrem Profil)", style=BREIT)
        self.meldung = Text("")
        if self.ist_ersteller:
            ende = toga.Button("Sammlung löschen", on_press=self.sammlung_loeschen)
        else:
            ende = toga.Button("Austreten", on_press=self.austreten)
        # Einladen steht oben: Toga schiebt Inhalte auf iOS nicht über die
        # Tastatur, ein Eingabefeld unten wäre beim Tippen verdeckt (Befund B1).
        self.ansicht(
            self.kopfzeile(f"Mitglieder: {sammlung.bezeichnung}", lambda: self.sammlung_zeigen(self.sammlung_id)),
            Text("Einladen (die Person ist sofort Mitglied):"),
            toga.Box(style=ZEILE, children=[
                self.einladen_eingabe, toga.Button("Einladen", on_press=self.einladen)
            ]),
            self.meldung,
            self.mitglieder_liste,
            ende,
            aktualisieren=self.mitglieder_aktualisieren,
        )
        self.mitglieder_aktualisieren()
        # Erst die gespeicherten Namen zeigen, dann den Stand des Servers holen.
        await self.mitglieder_laden()

    def mitglieder_aktualisieren(self):
        eigene_id = self.db.nutzer_id()
        self.mitglieder_liste.data = [
            texte.mitglied_zeile(m, eigene_id) for m in self.db.mitglieder(self.sammlung_id)
        ]

    async def mitglieder_laden(self):
        if noch_nicht_abgeglichen(self.db, self.sammlung_id):
            self.meldung.text = texte.NOCH_NICHT_ABGEGLICHEN
            return
        try:
            await self.verwalten(verwaltung.mitglieder, self.sammlung_id)
        except Exception as f:
            self.meldung.text = texte.fehler(f)
        self.mitglieder_aktualisieren()

    async def einladen(self, widget):
        nutzer_id = texte.nutzer_id(self.einladen_eingabe.value)
        if nutzer_id is None:
            self.meldung.text = "Das ist keine Nutzer-ID.\nSie steht im Profil der Person (36 Zeichen)."
            return
        if noch_nicht_abgeglichen(self.db, self.sammlung_id):
            self.meldung.text = texte.NOCH_NICHT_ABGEGLICHEN
            return
        try:
            await self.verwalten(verwaltung.einladen, self.sammlung_id, nutzer_id)
        except Exception as f:
            self.meldung.text = texte.fehler(f)
            return
        self.einladen_eingabe.value = ""
        self.meldung.text = "Eingeladen. Die Person sieht die Sammlung nach ihrem nächsten Abgleich."
        self.mitglieder_aktualisieren()

    async def mitglied_entfernen(self, widget, row, **kwargs):
        if row.nutzer_id == self.db.nutzer_id():
            self.meldung.text = "Als Ersteller kannst du nicht austreten, nur die Sammlung löschen."
            return
        if not await self.bestaetigen("Mitglied entfernen", f"{row.title} aus der Sammlung entfernen?"):
            return
        try:
            await self.verwalten(verwaltung.mitglied_entfernen, self.sammlung_id, row.nutzer_id)
        except Exception as f:
            self.meldung.text = texte.fehler(f)
            return
        self.meldung.text = f"{row.title} entfernt. Die Erfassungen bleiben erhalten."
        self.mitglieder_aktualisieren()

    async def austreten(self, widget):
        frage = "Die Sammlung und ihre Einträge verschwinden von diesem Gerät.\nAustreten?"
        if await self.bestaetigen("Austreten", frage):
            await self.sammlung_verlassen(verwaltung.austreten, "Ausgetreten.")

    async def sammlung_loeschen(self, widget):
        frage = "Die Sammlung wird für alle Mitglieder gelöscht.\nDas lässt sich nicht rückgängig machen."
        if await self.bestaetigen("Sammlung löschen", frage):
            await self.sammlung_verlassen(verwaltung.sammlung_loeschen, "Sammlung gelöscht.")

    async def sammlung_verlassen(self, funktion, erfolg: str):
        """Austreten oder Löschen: braucht den Server, danach zurück zur Startseite."""
        if noch_nicht_abgeglichen(self.db, self.sammlung_id):
            self.meldung.text = texte.NOCH_NICHT_ABGEGLICHEN
            return
        try:
            await self.verwalten(funktion, self.sammlung_id)
        except Exception as f:
            self.meldung.text = texte.fehler(f)
            return
        self.startseite_zeigen()
        self.meldung.text = erfolg

    # --- Profil: eigene Nutzer-ID, Server-Adresse ------------------------------------

    def profil_zeigen(self):
        # Mehrzeiliges Feld, schreibgeschützt: lässt sich auf iOS markieren und
        # kopieren (ein schreibgeschütztes einzeiliges Feld dagegen nicht).
        self.id_feld = toga.MultilineTextInput(value=self.db.nutzer_id(), readonly=True, style=Pack(height=56))
        self.server_feld = toga.TextInput(value=self.db.server_url(), style=BREIT)
        self.profil_meldung = Text("")
        # Auf dem iPhone sichtbar machen, ob Backup-Ausschluss und Schutzklasse
        # tatsächlich gesetzt sind (Test T20/T21); außerhalb von iOS leer.
        self.schutz_hinweis = Text(schutz.schutzstatus(self.db_pfad) or "")
        # Der Zugangsschlüssel ist erst nach einem Tippen zu sehen (Blick über die Schulter).
        self.schluessel_bereich = toga.Box(style=Pack(direction=COLUMN, gap=8), children=[
            toga.Button("Zugangsschlüssel anzeigen", on_press=self.schluessel_zeigen)
        ])
        self.ansicht(
            self.kopfzeile("Profil", self.startseite_zeigen),
            Text("Deine Nutzer-ID. Wer dich einladen will, braucht sie. Lange drücken, um sie zu kopieren."),
            self.id_feld,
            Text("Server-Adresse:"),
            toga.Box(style=ZEILE, children=[
                self.server_feld, toga.Button("Speichern", on_press=self.server_speichern)
            ]),
            self.profil_meldung,
            self.schutz_hinweis,
            self.schluessel_bereich,
            toga.Box(style=Pack(flex=1)),   # schiebt den Knopf nach unten
            toga.Button("Abmelden und Gerät zurücksetzen", on_press=self.abmelden),
        )

    def schluessel_zeigen(self, widget):
        """Zugangsschlüssel anzeigen: Damit meldet man sich nach dem Abmelden oder
        auf einem zweiten Gerät wieder an. Er wird nur auf dem Gerät gespeichert,
        der Server kennt nur seinen Hashwert."""
        self.schluessel_feld = toga.MultilineTextInput(value=self.db.token(), readonly=True, style=Pack(height=56))
        self.schluessel_bereich.clear()
        self.schluessel_bereich.add(Text(texte.SCHLUESSEL_HINWEIS), self.schluessel_feld)

    def server_speichern(self, widget):
        url = texte.server_url(self.server_feld.value)
        if url is None:
            self.profil_meldung.text = "Bitte eine Adresse mit http:// oder https:// angeben."
            return
        self.db.server_url_setzen(url)
        self.server_feld.value = url
        self.profil_meldung.text = "Gespeichert. Gilt ab dem nächsten Abgleich."
        self.anstossen()

    async def abmelden(self, widget):
        """Lokale Datenbank löschen und zur Anmeldung zurück, z. B. wenn der Server
        das Token nicht mehr kennt (401) oder das Gerät weitergegeben wird. Mit
        dem Zugangsschlüssel kommt man danach wieder in dasselbe Konto.

        Auf dem Server bleibt alles erhalten; nur dieses Gerät vergisst den
        Nutzer, seine Sammlungen und nicht übertragene Änderungen.
        """
        frage = "Alle Daten dieser App werden vom Gerät gelöscht. Wieder anmelden kannst du dich nur mit deinem Zugangsschlüssel aus dem Profil."
        ausstehend = self.db.anzahl_ausstehend()
        if ausstehend:
            frage += f"\n{ausstehend} noch nicht übertragene Änderung(en) gehen verloren."
        if not await self.bestaetigen("Abmelden", frage):
            return
        if self.gleicht_ab:   # der Hintergrund-Thread hat die Datei gerade offen
            self.profil_meldung.text = "Gerade läuft ein Abgleich.\nBitte gleich noch einmal versuchen."
            return
        self.db.schliessen()
        for pfad in (self.db_pfad, self.db_pfad.with_name(self.db_pfad.name + "-journal")):
            pfad.unlink(missing_ok=True)
        self.db = LokaleDatenbank(self.db_pfad)
        self.offline = False
        self.anmeldung_zeigen()


def main():
    return KennzeichenApp()
