"""Löschmarker regelmäßig aufräumen (Abschnitt 4.3.3, NFA-03).

Der Server ruft kurz nach dem Start und danach einmal täglich die Datenbankfunktion
loeschmarker_aufraeumen_regelmaessig auf (Migration 0008). Sie entfernt
Löschmarker, die älter als 30 Tage sind, und zieht die Löschgrenze nach.
"""

import asyncio
import logging

from app.db import transaktion

AUFRAEUMEN_ALLE = 24 * 60 * 60   # Sekunden
ERSTER_LAUF_NACH = 60            # Sekunden nach dem Start (der Start bleibt schnell;
                                 # die Tests setzen den Wert hoch, damit das Aufräumen
                                 # nicht mit dem Leeren der Tabellen kollidiert)

log = logging.getLogger("uvicorn.error")


def aufraeumen() -> int:
    """Einmal aufräumen; liefert die Zahl der entfernten Löschmarker."""
    with transaktion() as conn:   # ohne Nutzerkontext: die Funktion braucht keinen
        return conn.execute("SELECT loeschmarker_aufraeumen_regelmaessig()").fetchone()[0]


async def regelmaessig(alle: float | None = None, zuerst_nach: float | None = None) -> None:
    """Endlosschleife für den Hintergrund. Ein Fehler (z. B. Datenbank kurz nicht
    erreichbar) beendet sie nicht; der nächste Versuch folgt planmäßig."""
    await asyncio.sleep(ERSTER_LAUF_NACH if zuerst_nach is None else zuerst_nach)
    while True:
        try:
            anzahl = await asyncio.to_thread(aufraeumen)
            log.info("Löschmarker aufgeräumt: %d", anzahl)   # nur eine Zahl, kein Inhalt (NFA-06)
        except Exception as fehler:
            log.warning("Aufräumen fehlgeschlagen: %s", type(fehler).__name__)
        await asyncio.sleep(AUFRAEUMEN_ALLE if alle is None else alle)
