# kennzeichen-sync

Prototyp zur Bachelorarbeit „Strukturelle Datenisolation und Synchronisation in kollaborativen Datensammlungen am Beispiel einer Kfz-Kennzeichen-App“ (Heinrich-Heine-Universität Düsseldorf, 2026).

Mehrere Nutzer sammeln gemeinsam Kfz-Kennzeichen in Sammlungen. Unabhängige Sammlungen sind in der Datenbank selbst voneinander getrennt (PostgreSQL Row-Level Security), und jedes Gerät arbeitet offline mit einer lokalen SQLite-Datenbank, die es später mit dem Server abgleicht. Konflikte zwischen Erfassen und Löschen werden über Erfassungen mit eigener Kennung (OR-Set) aufgelöst.

Maßgeblich für die Arbeit ist der Stand mit der Markierung (Tag) `abgabe`.

## Aufbau

| Ordner / Datei | Inhalt |
|---|---|
| `backend/` | Server (Python, FastAPI): Schnittstelle, Abgleich, Migrationen (Alembic), Tests inkl. Negativ- und Konflikttests |
| `client/` | Client-Paket (reines Python, nur Standardbibliothek): lokale Datenbank, Erfassen/Löschen, Abgleich, Verwaltung. Wird von der App und von den Konflikttests verwendet |
| `app/` | iOS-App mit BeeWare (Briefcase, Toga) als Oberfläche über dem Client-Paket, siehe [`app/README.md`](app/README.md) |
| `docker-compose.yml` | PostgreSQL 17 für die Entwicklung (Port 5433) |
| `.env.example` | Vorlage für die lokale Konfiguration |

## Voraussetzungen

- [Docker](https://www.docker.com/) mit Compose
- [uv](https://docs.astral.sh/uv/) (installiert Python 3.12 und alle Abhängigkeiten selbst)
- nur für die App: ein Mac mit Xcode, siehe [`app/README.md`](app/README.md)

## Server starten

```bash
cp .env.example .env              # einmalig: lokale Konfiguration anlegen
docker compose up -d              # Datenbank starten
cd backend
uv run alembic upgrade head       # Schema aufbauen bzw. aktualisieren
uv run uvicorn app.main:app --reload
```

Die API läuft dann unter http://localhost:8000, die interaktive Dokumentation unter http://localhost:8000/docs. Damit ein iPhone im selben WLAN den Server erreicht, mit `--host 0.0.0.0` starten.

Der Server räumt abgelaufene Löschmarker (älter als 30 Tage) kurz nach dem Start und danach täglich selbst auf.

## Tests

```bash
cd backend && uv run pytest       # Server, Negativtests (N01–N32), Konflikttests (K1–K14)
cd client  && uv run pytest       # Client-Paket
cd app     && briefcase dev --test   # App mit toga-dummy, ohne Bildschirm (siehe app/README.md)
```

Die Server-Tests brauchen die laufende Datenbank aus `docker compose up -d`. Sie legen bei jedem Lauf eine eigene Testdatenbank `kennzeichen_test` an und bauen sie aus allen Migrationen neu auf; die Entwicklungsdatenbank bleibt unberührt.

## Lizenz

Keine Lizenz vergeben: Der Code darf eingesehen, aber nicht ohne Zustimmung weiterverwendet werden.
