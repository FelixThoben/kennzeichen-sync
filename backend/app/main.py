"""Einstiegspunkt der API. Starten mit: uv run uvicorn app.main:app --reload"""

import asyncio
from contextlib import asynccontextmanager, suppress

import psycopg
from fastapi import FastAPI, HTTPException, Request, status
from fastapi.responses import JSONResponse
from psycopg_pool import PoolTimeout

from app import aufraeumen
from app.db import pool, transaktion
from app.routen import nutzer, sammlungen, sync
from app.sammlungen import (
    ErstellerKannNichtAustreten,
    IdBereitsVergeben,
    KeineBerechtigung,
    NichtGefunden,
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Läuft einmal beim Start und einmal beim Beenden der API.
    pool.open()
    # Löschmarker kurz nach dem Start und danach täglich aufräumen (NFA-03).
    app.state.aufraeumen = asyncio.create_task(aufraeumen.regelmaessig())
    yield
    app.state.aufraeumen.cancel()
    with suppress(asyncio.CancelledError):
        await app.state.aufraeumen
    pool.close()


app = FastAPI(title="kennzeichen-sync", lifespan=lifespan)
app.include_router(nutzer.router)
app.include_router(sammlungen.router)
app.include_router(sync.router)


# --- Übersetzung der Fachfehler in HTTP-Antworten ------------------------------
# Die Fachlogik (app/sammlungen.py) kennt keine HTTP-Codes. Hier wird an einer
# Stelle festgelegt, welcher Fehler zu welcher Antwort wird.

def _antwort(code: int, meldung: str) -> JSONResponse:
    return JSONResponse(status_code=code, content={"detail": meldung})


@app.exception_handler(NichtGefunden)
def _nicht_gefunden(request: Request, fehler: NichtGefunden):
    return _antwort(status.HTTP_404_NOT_FOUND, fehler.meldung)


@app.exception_handler(KeineBerechtigung)
def _keine_berechtigung(request: Request, fehler: KeineBerechtigung):
    return _antwort(status.HTTP_403_FORBIDDEN, "Nur der Ersteller der Sammlung darf das")


@app.exception_handler(ErstellerKannNichtAustreten)
def _ersteller_austritt(request: Request, fehler: ErstellerKannNichtAustreten):
    return _antwort(
        status.HTTP_409_CONFLICT,
        "Der Ersteller kann nicht austreten, sondern nur die Sammlung löschen",
    )


@app.exception_handler(IdBereitsVergeben)
def _id_vergeben(request: Request, fehler: IdBereitsVergeben):
    return _antwort(status.HTTP_409_CONFLICT, "Diese ID ist bereits vergeben")


# --- Health-Check --------------------------------------------------------------

@app.get("/health")
def health():
    """Prüft, ob die API läuft und die Datenbank erreichbar ist."""
    try:
        with transaktion() as conn:
            conn.execute("SELECT 1")
    except (PoolTimeout, psycopg.OperationalError):
        raise HTTPException(status_code=503, detail="Datenbank nicht erreichbar")
    return {"status": "ok"}
