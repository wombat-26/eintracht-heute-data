#!/usr/bin/env python3
"""Offline-Test: Nachkorrektur beendeter Spiele aus OpenLigaDB.

Lauf: python3 test_nachkorrektur.py   (aus tools/)

Anlass: Eintracht Frankfurt - Werder Bremen am 05.12.2026. OpenLigaDB
fuehrte das Eigentor zum 1:1 zuerst als "Friend", nach Abpfiff wurde dort
"Marco Friedl" eingetragen. Der Seed hatte "Friend" schon als beendet
gespeichert, und upsert() ersetzte die Torliste nicht mehr.
"""
import os, sys
from datetime import date, datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import seedkit

HEUTE = datetime.now(timezone.utc).date()


def tor(minute, name, heim, eigentor=False):
    return {"minute": minute, "scorer": name, "forHome": heim,
            "isPenalty": False, "isOwnGoal": eigentor}


def spiel(tore, datum=None, gender="men", hs=2, as_=1):
    datum = datum or HEUTE.isoformat()
    return {"id": f"{datum.replace('-', '')}-eintrach-werderbr",
            "date": f"{datum}T18:30:00", "kickoffText": "18:30",
            "competition": "bundesliga", "season": "2026/27", "matchday": 12,
            "homeTeam": "Eintracht Frankfurt", "awayTeam": "Werder Bremen",
            "homeScore": hs, "awayScore": as_, "halftimeHome": 1,
            "halftimeAway": 1, "isFinished": True, "goalsLoaded": True,
            "note": None, "sourceUrl": None,
            "goals": seedkit.normalize_goals(tore), "gender": gender}


BESTAND = [tor(20, "Mick Schmetgens", False), tor(29, "Friend", True, True),
           tor(64, "Farès Chaïbi", True)]
KORRIGIERT = [tor(20, "M.Schmetgens", False), tor(29, "Marco Friedl", True, True),
              tor(64, "F. Chaïbi", True)]

fehler = 0


def pruefe(bedingung, text):
    global fehler
    if not bedingung:
        print(f"FEHLER: {text}")
        fehler += 1


def namen(m):
    return [g["scorer"] for g in m["goals"]]


# 1. Korrektur kommt an, ausgeschriebene Namen bleiben
m, geaendert = seedkit.upsert(spiel(BESTAND), spiel(KORRIGIERT))
pruefe(geaendert, "Korrektur nicht uebernommen")
pruefe(namen(m) == ["Mick Schmetgens", "Marco Friedl", "Farès Chaïbi"],
       f"falsche Namen: {namen(m)}")

# 2. Zweiter Lauf mit denselben Daten aendert nichts mehr
m2, geaendert2 = seedkit.upsert(m, spiel(KORRIGIERT))
pruefe(not geaendert2, "zweiter Lauf aendert erneut")

# 3. Nur Nachname oder Platzhalter verdraengt keinen vollen Namen
m, geaendert = seedkit.upsert(
    spiel(BESTAND), spiel([tor(20, "–", False), tor(29, "Friend", True, True),
                           tor(64, "Chaïbi", True)]))
pruefe(not geaendert, f"schwaechere Schreibweise ersetzt Namen: {namen(m)}")

# 4. Aelter als NACHKORREKTUR_TAGE: Torliste bleibt fest
alt = date.fromordinal(HEUTE.toordinal() - seedkit.NACHKORREKTUR_TAGE - 1).isoformat()
m, geaendert = seedkit.upsert(spiel(BESTAND, alt), spiel(KORRIGIERT, alt))
pruefe(not geaendert, "altes Spiel wurde nachkorrigiert")

# 5. Frauenspiele: andere Quellen, keine Nachkorrektur
m, geaendert = seedkit.upsert(spiel(BESTAND, gender="women"),
                              spiel(KORRIGIERT, gender="women"))
pruefe(not geaendert, "Frauenspiel wurde nachkorrigiert")

# 6. Unvollstaendige Liste ersetzt keine vollstaendige
m, geaendert = seedkit.upsert(spiel(BESTAND), spiel(KORRIGIERT[:2]))
pruefe(not geaendert, "halbe Torliste hat die ganze ersetzt")

if __name__ == "__main__":
    print("OK" if not fehler else f"{fehler} Fehler")
    sys.exit(1 if fehler else 0)
