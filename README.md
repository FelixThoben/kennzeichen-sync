# kennzeichen-sync

Prototyp zur Bachelorarbeit „Strukturelle Datenisolation und Synchronisation in kollaborativen Datensammlungen am Beispiel einer Kfz-Kennzeichen-App“ (HHU Düsseldorf, 2026).

## Aufbau

- `docker-compose.yml` – lokale PostgreSQL-Datenbank
- `backend/` – Server: API, Migrationen, Tests
- `client/` – folgt

## Starten

Voraussetzungen: Docker (mit Compose) und [uv](https://docs.astral.sh/uv/).

```bash
cp .env.example .env              # einmalig: lokale Konfiguration anlegen
docker compose up -d              # Datenbank starten
cd backend
uv run alembic upgrade head       # Schema aufbauen bzw. aktualisieren
uv run uvicorn app.main:app --reload
```

Die API läuft dann unter http://localhost:8000, die interaktive Dokumentation unter http://localhost:8000/docs.

## Tests

```bash
cd backend
uv run pytest
```

Die Tests brauchen eine laufende Datenbank mit aktuellem Schema (siehe oben).
