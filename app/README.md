# Kennzeichen-App (BeeWare)

Oberfläche des Prototyps für iOS. Die Logik steckt im Client-Paket (`../client`).

Ansichten: Anmeldung, Startseite (Erfassen, Sammlungen, Abgleich), Neue Sammlung,
Sammlung (Einträge, Suche, Löschen per Wischen), Mitglieder (Einladen, Entfernen,
Austreten, Löschen), Profil (eigene Nutzer-ID, Zugangsschlüssel, Server-Adresse, Abmelden).

```bash
python3 -m venv .venv && .venv/bin/pip install briefcase   # einmalig: Briefcase installieren
source .venv/bin/activate
uv build --wheel --directory ../client     # Client-Paket als Wheel bauen
briefcase dev --test                       # App-Tests (toga_dummy, ohne Bildschirm)
briefcase create iOS                       # Xcode-Projekt einmalig erzeugen
briefcase open iOS                         # in Xcode öffnen: Team wählen, iPhone wählen, Run
```

Auf dem iPhone: Mac und iPhone im selben WLAN, Server mit
`uv run uvicorn app.main:app --host 0.0.0.0 --port 8000` starten und in der App
`http://<IP des Macs>:8000` eintragen (`ipconfig getifaddr en0`).

Nach Änderungen an der App selbst: `briefcase update iOS`, dann in Xcode Run.
Nach Änderungen am Client: Wheel neu bauen, `briefcase update iOS -r`, dann in Xcode Run.
Mit kostenloser Apple-ID läuft die App 7 Tage; danach in Xcode erneut Run (Daten bleiben).
