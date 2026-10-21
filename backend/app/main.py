"""Einstiegspunkt der API. Starten mit: uv run uvicorn app.main:app --reload"""

from contextlib import asynccontextmanager

import psycopg
from fastapi import FastAPI, HTTPException
from psycopg_pool import PoolTimeout

from app.db import pool, transaktion


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Läuft einmal beim Start und einmal beim Beenden der API.
    pool.open()
    yield
    pool.close()


app = FastAPI(title="kennzeichen-sync", lifespan=lifespan)


@app.get("/health")
def health():
    """Prüft, ob die API läuft und die Datenbank erreichbar ist."""
    try:
        with transaktion() as conn:
            conn.execute("SELECT 1")
    except (PoolTimeout, psycopg.OperationalError):
        raise HTTPException(status_code=503, detail="Datenbank nicht erreichbar")
    return {"status": "ok"}
