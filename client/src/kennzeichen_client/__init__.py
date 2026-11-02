"""Client des Kennzeichen-Prototyps.

Enthält alles, was auf dem Gerät passiert, aber keine Oberfläche: Schreibweise
der Kennzeichen, lokale Datenbank, Änderungsprotokoll und (ab Do) den Abgleich
mit dem Server. Genutzt von den Konflikttests und von der iOS-App.

Reines Python (nur Standardbibliothek), damit es auch unter iOS läuft.
"""
