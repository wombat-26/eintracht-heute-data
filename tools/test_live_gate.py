#!/usr/bin/env python3
"""Offline-Test: Entscheidung des gate-Jobs (live_gate.entscheide).

Lauf: python3 test_live_gate.py   (aus tools/)

Anlass: Gladbach - Eintracht am 12.12.2026, Anstoss 18:30 Uhr. Der einzige
Livefenster-Lauf des Abends kam von GitHub erst um 01:39 Uhr und wurde
verworfen, weil kein Spiel mehr lief - obwohl das Ergebnis im Seed fehlte.
"""
import os, sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import live_gate as g

LIVE_CRON = "7,37 9-23 * * 6"


def spiel(datum, fertig=False):
    return {"date": datum, "homeTeam": "Borussia Mönchengladbach",
            "awayTeam": "Eintracht Frankfurt", "gender": "men",
            "isFinished": fertig}


def um(iso):
    return datetime.fromisoformat(iso).replace(tzinfo=g.BERLIN)


fehler = 0


def pruefe(erwartet, matches, jetzt, text, event="schedule", cron=LIVE_CRON):
    global fehler
    run, grund = g.entscheide(matches, um(jetzt), event, cron)
    if run != erwartet:
        print(f"FEHLER: {text} – run={run} ({grund})")
        fehler += 1


offen = [spiel("2026-12-12T18:30:00")]
fertig = [spiel("2026-12-12T18:30:00", fertig=True)]

pruefe(True, offen, "2026-12-12T19:30", "laufendes Spiel")
pruefe(True, offen, "2026-12-13T01:39", "verspaeteter Lauf, Ergebnis fehlt (12.12.2026)")
pruefe(False, fertig, "2026-12-13T01:39", "Ergebnis schon da")
pruefe(False, offen, "2026-12-12T17:00", "vor dem Anstoss")
pruefe(False, offen, "2026-12-16T09:00", "laenger als UEBERFAELLIG_TAGE offen")
pruefe(True, [spiel("2026-12-12T00:00:00")], "2026-12-13T08:00",
       "Anstosszeit unbekannt, am Folgetag offen")
pruefe(False, [spiel("2026-12-12T00:00:00")], "2026-12-12T10:00",
       "Anstosszeit unbekannt, vor dem Nachmittag")
pruefe(True, [], "2026-12-13T05:20", "Grundlauf", cron="20 5,19,21 * * *")
pruefe(True, [], "2026-12-13T05:20", "manueller Lauf", event="workflow_dispatch", cron="")

if __name__ == "__main__":
    print("Alle Pruefungen bestanden." if not fehler else f"{fehler} Fehler")
    sys.exit(1 if fehler else 0)
