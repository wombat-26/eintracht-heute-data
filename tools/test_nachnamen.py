#!/usr/bin/env python3
"""Offline-Test: blosse Nachnamen aus dem Bestand ausschreiben
(update_seed.schreibe_nachnamen_aus).

Lauf: python3 test_nachnamen.py   (aus tools/)

Anlass: Gladbach - Eintracht am 12.12.2026. OpenLigaDB fuehrte das 1:0 als
"Neuhaus". Abkuerzungsaufloesung und Wikidata greifen nur bei "F. Neuhaus",
der Name blieb ohne Vornamen stehen.
"""
import os, sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import seedkit
import update_seed as us

HEUTE = datetime.now(timezone.utc).date().isoformat()
GLADBACH, SGE = "Borussia Mönchengladbach", "Eintracht Frankfurt"


def tor(minute, name, heim, eigentor=False):
    return {"minute": minute, "scorer": name, "forHome": heim,
            "isPenalty": False, "isOwnGoal": eigentor}


def spiel(mid, datum, heim, gast, tore, saison="2026/27", gender="men"):
    hs = sum(1 for t in tore if t["forHome"])
    return {"id": mid, "date": f"{datum}T18:30:00", "kickoffText": "18:30",
            "competition": "bundesliga", "season": saison, "matchday": 1,
            "homeTeam": heim, "awayTeam": gast, "homeScore": hs,
            "awayScore": len(tore) - hs, "halftimeHome": None,
            "halftimeAway": None, "isFinished": True, "goalsLoaded": True,
            "note": None, "sourceUrl": None,
            "goals": seedkit.normalize_goals(tore), "gender": gender}


# Bestand: Florian Neuhaus traf frueher fuer Gladbach.
FRUEHER = spiel("20241019-borussia-eintrach", "2024-10-19", GLADBACH, SGE,
                [tor(10, "Florian Neuhaus", True)], saison="2024/25")

fehler = 0


def pruefe(bedingung, text):
    global fehler
    if not bedingung:
        print(f"FEHLER: {text}")
        fehler += 1


def namen(m):
    return [g["scorer"] for g in m["goals"]]


def lauf(*spiele):
    liste = [FRUEHER, *spiele]
    korr = us.schreibe_nachnamen_aus(liste)
    return liste[1:], korr


# 1. Der Fall vom 12.12.2026
heute = spiel("20261212-borussia-eintrach", HEUTE, GLADBACH, SGE,
              [tor(6, "Neuhaus", True), tor(36, "Younes Ebnoutalib", False)])
(m,), korr = lauf(heute)
pruefe(namen(m) == ["Florian Neuhaus", "Younes Ebnoutalib"], f"Neuhaus nicht aufgeloest: {namen(m)}")
pruefe(korr == [(heute["id"], "Neuhaus", "Florian Neuhaus")], f"Korrekturliste: {korr}")
pruefe(namen(heute)[0] == "Neuhaus", "Eingabe-Dict wurde veraendert")

# 2. Anderer Verein: kein Treffer
anders = spiel("20261212-eintrach-werderbr", HEUTE, SGE, "Werder Bremen",
               [tor(6, "Neuhaus", False)])
(m,), korr = lauf(anders)
pruefe(namen(m) == ["Neuhaus"] and not korr, f"Namensvetter anderer Verein aufgeloest: {namen(m)}")

# 3. Eigentor: Der Schuetze spielt fuer die Mannschaft, gegen die es zaehlt
eigentor = spiel("20261212-eintrach-borussia", HEUTE, SGE, GLADBACH,
                 [tor(6, "Neuhaus", True, eigentor=True)])
(m,), korr = lauf(eigentor)
pruefe(namen(m) == ["Florian Neuhaus"], f"Eigentor falsch zugeordnet: {namen(m)}")

# 4. Mehrdeutig: zwei Neuhaus fuer Gladbach im Bestand
zweiter = spiel("20250301-borussia-eintrach", "2025-03-01", GLADBACH, SGE,
                [tor(80, "Tim Neuhaus", True)], saison="2024/25")
liste = [FRUEHER, zweiter, spiel("20261212-borussia-eintrach", HEUTE, GLADBACH, SGE,
                                 [tor(6, "Neuhaus", True)])]
korr = us.schreibe_nachnamen_aus(liste)
pruefe(namen(liste[2]) == ["Neuhaus"] and not korr, f"Mehrdeutigen Nachnamen aufgeloest: {namen(liste[2])}")

# 5. Abkuerzung, Platzhalter und alte Saison bleiben unberuehrt
rest = spiel("20261212-borussia-eintrach", HEUTE, GLADBACH, SGE,
             [tor(6, "F. Neuhaus", True), tor(7, "–", True)])
alt = spiel("20240101-borussia-eintrach", "2024-01-01", GLADBACH, SGE,
            [tor(6, "Neuhaus", True)], saison="2023/24")
(m1, m2), korr = lauf(rest, alt)
pruefe(namen(m1) == ["F. Neuhaus", "–"] and namen(m2) == ["Neuhaus"] and not korr,
       f"Unbeteiligte Namen veraendert: {namen(m1)} {namen(m2)}")

# 6. Naechster Lauf: OpenLigaDB liefert weiter "Neuhaus", der volle Name haelt
(fest,), _ = lauf(heute)
naechster, geaendert = seedkit.upsert(fest, heute)
pruefe(not geaendert and namen(naechster)[0] == "Florian Neuhaus",
       f"Voller Name vom naechsten Lauf ueberschrieben: {namen(naechster)}")

if __name__ == "__main__":
    print("Alle Pruefungen bestanden." if not fehler else f"{fehler} Fehler")
    sys.exit(1 if fehler else 0)
