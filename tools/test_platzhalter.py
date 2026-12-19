#!/usr/bin/env python3
"""Offline-Test: Platzhalter "–" zaehlen nicht als Torschuetzennamen.

Lauf: python3 test_platzhalter.py   (aus tools/)

Anlass: Eintracht - SC Freiburg (Frauen) am 18.12.2026. OpenLigaDB lieferte
waehrend des Spiels drei Tore ohne Namen, der Seed speicherte "–". Nach
Abpfiff kamen die Namen, upsert() ersetzte die Liste aber nicht, weil "–"
als Name galt.
"""
import os, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import seedkit


def tor(minute, name):
    return {"minute": minute, "scorer": name, "forHome": True,
            "isPenalty": False, "isOwnGoal": False}


def spiel(tore, fertig=True, gender="women"):
    return {"id": "20261218-eintrach-scfreibu", "date": "2026-12-18T18:30:00",
            "kickoffText": "18:30", "competition": "bundesliga", "season": "2026/27",
            "matchday": 13, "homeTeam": "Eintracht Frankfurt", "awayTeam": "SC Freiburg",
            "homeScore": 3, "awayScore": 0, "halftimeHome": 3, "halftimeAway": 0,
            "isFinished": fertig, "goalsLoaded": True, "note": None, "sourceUrl": None,
            "goals": seedkit.normalize_goals(tore), "gender": gender}


fehler = 0


def pruefe(bedingung, text):
    global fehler
    if not bedingung:
        print(f"FEHLER: {text}")
        fehler += 1


PLATZ = [tor(None, "–"), tor(None, "–"), tor(None, "–")]
NAMEN = [tor(6, "Erëleta Memeti"), tor(39, "Nina Lührßen"), tor(41, "Rebecka Blomqvist")]

# 1. Der Fall vom 18.12.2026
m, geaendert = seedkit.upsert(spiel(PLATZ), spiel(NAMEN))
pruefe(geaendert and [g["scorer"] for g in m["goals"]] == [g["scorer"] for g in NAMEN],
       f"Namen nicht uebernommen: {[g['scorer'] for g in m['goals']]}")
pruefe([g["minute"] for g in m["goals"]] == [6, 39, 41], "Minuten nicht uebernommen")

# 2. Gepflegte Namen bleiben gegen eine Liste aus Platzhaltern
m, geaendert = seedkit.upsert(spiel(NAMEN), spiel(PLATZ))
pruefe(not geaendert, "Platzhalter haben Namen ersetzt")

# 3. Gepflegte Namen bleiben gegen andere Schreibweisen (Frauen: keine Nachkorrektur)
m, geaendert = seedkit.upsert(spiel(NAMEN), spiel([tor(6, "E. Memeti"), tor(39, "Lührßen"),
                                                    tor(41, "R. Blomqvist")]))
pruefe(not geaendert, "Gepflegte Namen durch schwaechere ersetzt")

pruefe(not seedkit.ist_echter_name("–") and not seedkit.ist_echter_name(" unbekannt ")
       and not seedkit.ist_echter_name("") and seedkit.ist_echter_name("Nina Lührßen"),
       "ist_echter_name")

if __name__ == "__main__":
    print("Alle Pruefungen bestanden." if not fehler else f"{fehler} Fehler")
    sys.exit(1 if fehler else 0)
