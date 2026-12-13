#!/usr/bin/env python3
"""Einstiegspunkt der GitHub Action: Quellen abfragen, in den Seed mergen,
validieren, Artefakte schreiben.

Grundregeln (siehe PLAN):
  1. Nie neu generieren, nur ergaenzen. Der Seed enthaelt Daten aus
     eintracht-archiv.de (sourceUrl, Torschuetzennamen, Notizen), die keine
     API liefert.
  2. Upsert-Semantik der App exakt spiegeln (seedkit.upsert).
  3. Bestehende IDs niemals umschreiben.
  4. Abbruch statt Notfallreparatur - lieber veraltet als kaputt.
  5. Kein Commit ohne inhaltliche Aenderung.
  6. gender aus dem Liga-Kuerzel, nie aus der API raten.
"""
import argparse, collections, json, gzip, hashlib, os, sys, time
from datetime import datetime, timezone, timedelta, date

from seedkit import (merge, validate, content_hash, canon_dump, MATCH_FIELDS,
                     spieltag_plausibilitaet, zerlege_abkuerzung)
import providers
import wikidata_namen

# gender ergibt sich allein aus dem abgefragten Liga-Kuerzel.
#
# "dfb" ist der DFB-Pokal der Maenner. Erst ab 2026 abgefragt, aus demselben
# Grund wie bei bl1: Abgeschlossene Runden stehen kuratiert im Seed, und
# OpenLigaDB weicht bei alten Spielzeiten in Terminen und Vereinsschreibweisen
# ab - was ueber die Match-ID Dubletten erzeugt. Optional, weil die Eintracht
# nach einem Pokal-Aus in der Saison gar nicht mehr vorkommt; eine leere
# Antwort ist dann der Normalfall.
LIGEN = [
    {"shortcut": "bl1",  "gender": "men",   "first": 2003, "optional": False},
    {"shortcut": "dfb",  "gender": "men",   "first": 2026, "optional": True},
    {"shortcut": "ffb1", "gender": "women", "first": 2026, "optional": True},
    {"shortcut": "wsc",  "gender": "women", "first": 2026, "optional": True},
]
# ESPN-Wettbewerbe als Paar aus Slug und Wettbewerb im Seed.
#
# Frueher eine reine Slug-Liste, weil nur die Women's Champions League
# angebunden war und providers.espn() "championsLeague" als Standard setzt.
# Seit 2025/26 gibt es mit dem UEFA Women's Europa Cup einen zweiten
# europaeischen Frauenwettbewerb - wer in der CL-Qualifikation ausscheidet,
# landet dort. Er laeuft im Seed als "europacup", die App beschriftet das
# neutral als "Europapokal".
ESPN_SLUGS = [
    ("uefa.wchampions_qual", "championsLeague"),
    ("uefa.wchampions",      "championsLeague"),
    ("uefa.w.europa",        "europacup"),
]

# DFB-Datencenter: Spielplan des DFB-Pokals der Frauen (providers.dfb_spiele),
# gelesen von der Vereinsspielplan-Seite, eine Anfrage je Saison.
#
# Torschuetzen holt die Pipeline dort nicht mehr. Abgekuerzte Vornamen aus
# OpenLigaDB ("T. Moffi") loest wikidata_namen auf, siehe WIKIDATA_AB_SAISON.
# Bei den Frauen fuehrt OpenLigaDB gar keine Torschuetzinnen; die der
# Bundesliga kommen von Sportschau (SPORTSCHAU_TORE_AB_SAISON), der Rest von
# eintracht-archiv.de.
#
# Faellt die Quelle aus, bleibt die Ergaenzung aus - das ist kein Datenfehler
# und faerbt den Lauf nicht rot.
#
# Erst ab 2026, weil aeltere Saisons kuratiert aus eintracht-archiv.de stammen
# - dieselbe Begruendung wie bei bl1 und dfb.
DFB_AB_SAISON = 2026

# Abgleich von Terminen und Ergebnissen gegen sportschau.de
# (providers.sportschau_abgleich): zwei Anfragen je Lauf, siehe ABGLEICH.
# Gleiche Grenze wie oben und aus demselben Grund.
ABGLEICH_AB_SAISON = 2026

# Torschuetzinnen der Frauen-Bundesliga aus dem Sportschau-Liveticker
# (providers.sportschau_torschuetzinnen). OpenLigaDB fuehrt sie nicht, und
# eintracht-archiv.de traegt erst Tage spaeter nach. Je Lauf hoechstens so
# viele Spiele, jedes mit einem Liveticker und gegebenenfalls einer
# Spieltagsseite; im Normalbetrieb ist es ein neues Spiel pro Woche.
SPORTSCHAU_TORE_AB_SAISON = 2026
SPORTSCHAU_MAX_SPIELE = 3

# Abgekuerzte Torschuetzennamen ueber Wikidata ausschreiben
# (wikidata_namen.py). Gleiche Grenze wie beim DFB und aus demselben Grund:
# Aeltere Saisons haben ihre Namen kuratiert aus eintracht-archiv.de, da
# gehoert nichts hinein, was eine Abfrage "errät".
WIKIDATA_AB_SAISON = 2026

# Quellenlinks auf eintracht-archiv.de.
#
# Die URL ergibt sich aus Datum und Geschlecht (siehe providers.archiv_urls),
# zu recherchieren ist nichts. Geprueft werden muss trotzdem: Die Seiten
# entstehen von Hand und mit Verzug, ein blind gesetzter Link zeigte sonst
# auf eine 404-Seite.
#
# Deshalb laeuft das nicht bei jedem Lauf mit, sondern nur, wenn
# --archiv-links gesetzt ist - im Workflow der Lauf am 1. und 15. Jeder
# Versuch kostet eine Anfrage, und ein Spiel, dessen Seite noch fehlt,
# bleibt bis zum naechsten Mal offen.
ARCHIV_MAX_PRUEFUNGEN = 25

# OpenLigaDB-Ligen, deren Datensaetze gegen die Sportschau-Uebersicht des
# aktuellen Spieltags geprueft werden (providers.sportschau_abgleich). Die
# Frauen-Bundesliga, weil OpenLigaDB dort nachweislich unzuverlaessig ist,
# die Maenner-Bundesliga zur Sicherheit. Der DFB-Pokal fehlt bewusst: Der
# Abgleich ordnet ueber den Spieltag zu, und Pokalrunden sind keiner.
ABGLEICH = {"ffb1": ("bundesliga", "women"),
            "bl1":  ("bundesliga", "men")}


def wikidata_kandidaten(matches, ab_saison=WIKIDATA_AB_SAISON):
    """Spiele neuerer Saisons mit mindestens einem abgekuerzten Torschuetzen,
    neueste zuerst.

    Die Reihenfolge zaehlt, weil wikidata_namen.MAX_ABFRAGEN die Anfragen je
    Lauf begrenzt: Bei einem Rueckstand kommen zuerst die Spiele dran, die
    die App gerade anzeigt.
    """
    out = []
    for m in matches:
        try:
            start = int((m.get("season") or "")[:4])
        except ValueError:
            continue
        if start < ab_saison:
            continue
        if any(zerlege_abkuerzung(g.get("scorer") or "") for g in m.get("goals") or []):
            out.append(m)
    return sorted(out, key=lambda m: m.get("date") or "", reverse=True)


# Platzhalter fuer Tore ohne Namen - kein Nachname, den man aufloesen koennte.
PLATZHALTER = {"", "–", "unbekannt"}


def verein_des_schuetzen(m, g):
    """Verein, fuer den der Torschuetze spielt. Bei einem Eigentor ist das
    die Mannschaft, gegen die das Tor zaehlt."""
    heim = bool(g.get("forHome")) != bool(g.get("isOwnGoal"))
    return m.get("homeTeam") if heim else m.get("awayTeam")


def schreibe_nachnamen_aus(matches, ab_saison=WIKIDATA_AB_SAISON):
    """Ergaenzt Torschuetzen, die nur mit Nachnamen gefuehrt werden.

    OpenLigaDB fuehrt manche Spieler ohne Vornamen ("Neuhaus" beim 2:2 in
    Gladbach am 12.12.2026). providers.loese_abkuerzung() greift nur bei
    "F. Neuhaus", Wikidata sucht nur abgekuerzte Namen - ein blosser
    Nachname blieb deshalb dauerhaft stehen.

    Aufgeloest wird nur eindeutig: Im Bestand gibt es GENAU EINEN
    ausgeschriebenen Namen mit diesem Nachnamen, der schon einmal fuer
    denselben Verein getroffen hat (gleiches Geschlecht). Der Verein schuetzt
    vor Namensvettern bei anderen Klubs. Sonst bleibt der Nachname stehen.

    Aendert `matches` an Ort und Stelle, aber nur ueber neue Listeneintraege:
    Die Spiel-Dicts koennen dieselben Objekte sein wie im geladenen Seed, und
    der Vergleich vorher/nachher darf sie nicht mitveraendern.

    Rueckgabe: Liste aus (Spiel-ID, Nachname, voller Name).
    """
    bestand = collections.defaultdict(set)
    for m in matches:
        for g in m.get("goals") or []:
            s = (g.get("scorer") or "").strip()
            if " " not in s or zerlege_abkuerzung(s):
                continue
            nachname = s.rsplit(" ", 1)[1]
            bestand[(m.get("gender"), verein_des_schuetzen(m, g), nachname)].add(s)

    korrekturen = []
    for i, m in enumerate(matches):
        try:
            start = int((m.get("season") or "")[:4])
        except ValueError:
            continue
        if start < ab_saison:
            continue
        neue_tore, geaendert = [], False
        for g in m.get("goals") or []:
            s = (g.get("scorer") or "").strip()
            kandidaten = set()
            if s not in PLATZHALTER and " " not in s and not zerlege_abkuerzung(s):
                kandidaten = bestand.get(
                    (m.get("gender"), verein_des_schuetzen(m, g), s), set())
            if len(kandidaten) == 1:
                voll = next(iter(kandidaten))
                neue_tore.append({**g, "scorer": voll})
                korrekturen.append((m["id"], s, voll))
                geaendert = True
            else:
                neue_tore.append(g)
        if geaendert:
            matches[i] = {**m, "goals": neue_tore}
    return korrekturen


def melde(text):
    """Schreibt eine Zeile zusaetzlich in die Job-Zusammenfassung von GitHub
    Actions. Was dort steht, sieht man auf der Uebersichtsseite des Laufs,
    ohne das Protokoll aufzuklappen."""
    ziel = os.environ.get("GITHUB_STEP_SUMMARY")
    if ziel:
        with open(ziel, "a", encoding="utf-8") as f:
            f.write(text + "\n")


def aktuelle_saison(heute=None):
    heute = heute or date.today()
    return heute.year if heute.month >= 8 else heute.year - 1


def roster(seed, gender):
    """Bereits bekannte, ausgeschriebene Torschuetzennamen eines Geschlechts.

    Grundlage fuer providers.loese_abkuerzung(). Nach Geschlecht getrennt,
    damit ein abgekuerzter Herrenname nicht auf eine gleichnamige Spielerin
    trifft - "E. Baum" haette sonst "Lisa Baum" als Kandidatin.
    """
    namen = set()
    for m in seed:
        if m.get("gender") != gender:
            continue
        for g in m.get("goals") or []:
            s = (g.get("scorer") or "").strip()
            if s and " " in s:
                namen.add(s)
    return namen


def torluecken(matches, saison, competition, gender):
    """Beendete Spiele mit fehlender oder mangelhafter Torliste.
    -> (kandidaten, unvollstaendig)

    Fehlt die Liste ganz oder steht dort ein abgekuerzter oder leerer Name,
    ist das ein Kandidat: upsert() ersetzt eine Torliste, sobald die neue
    weniger Abkuerzungen enthaelt.

    Weniger Eintraege als Tore im Endstand gehen NICHT in die Kandidaten.
    upsert() ersetzt eine vorhandene, benannte Torliste nicht, auch keine
    halbe; ein Abruf verbraeuchte also in jedem Lauf eine Seite, ohne je
    etwas zu aendern. Solche Spiele kommen als zweite Liste zurueck und werden
    protokolliert: Sie gehoeren an der Quelle korrigiert.

    Torlose Spiele fallen ganz heraus - bei einem 0:0 gibt es nichts nachzutragen.
    """
    label = f"{saison}/{str(saison + 1)[-2:]}"
    kandidaten, unvollstaendig = {}, []
    for m in matches:
        if (m.get("gender") != gender or m.get("competition") != competition
                or m.get("season") != label or m.get("homeScore") is None):
            continue
        tore = (m.get("homeScore") or 0) + (m.get("awayScore") or 0)
        if tore == 0:
            continue
        gs = m.get("goals") or []
        namen_unklar = any(zerlege_abkuerzung(g.get("scorer") or "")
                           or not (g.get("scorer") or "").strip()
                           or g.get("scorer") == "–" for g in gs)
        if not gs or namen_unklar:
            kandidaten[m["id"]] = m
        elif len(gs) < tore:
            unvollstaendig.append(f"{m['id']} ({len(gs)} von {tore} Toren)")
    return kandidaten, unvollstaendig


def archivluecken(matches, saison, heute=None):
    """Spiele einer Saison ohne Quellenlink, deren Archivseite existieren kann.

    Geschlecht und Wettbewerb spielen keine Rolle - das Archiv fuehrt alles
    unter demselben Datumsschema.

    Kuenftige Partien fallen heraus: Die Seite entsteht erst nach dem Spiel,
    ein Versuch waere garantiert vergeblich. Alles andere bleibt Kandidat,
    auch ueber mehrere Laeufe hinweg, weil das Archiv von Hand gepflegt wird
    und Tage bis Wochen hinterherhaengt.
    """
    heute = (heute or date.today()).isoformat()
    label = f"{saison}/{str(saison + 1)[-2:]}"
    return {m["id"]: m for m in matches
            if m.get("season") == label
            and not (m.get("sourceUrl") or "").strip()
            and m.get("date", "")[:10] <= heute}


def sammle(saisons, espn_tage, log, seed=None, archiv=False):
    gefunden = []
    rosters = {g: roster(seed or [], g) for g in ("men", "women")}
    for cfg in LIGEN:
        for s in saisons:
            if s < cfg["first"]:
                continue
            try:
                roh = providers.openligadb(cfg["shortcut"], s, cfg["gender"],
                                           roster=rosters.get(cfg["gender"]))
            except Exception as e:
                stufe = "Hinweis" if cfg["optional"] else "FEHLER"
                log(f"  {stufe}: {cfg['shortcut']}/{s} nicht abrufbar – {e}")
                if not cfg["optional"]:
                    raise
                continue
            ok, verworfen, verdaechtig = spieltag_plausibilitaet(roh)
            if verworfen:
                log(f"  {cfg['shortcut']}/{s}: {len(verworfen)} Spiele mit vertauschtem "
                    f"Tag/Monat verworfen (Spieltage {verdaechtig})")
            log(f"  {cfg['shortcut']}/{s}: {len(ok)} Spiele")

            abgleich = ABGLEICH.get(cfg["shortcut"])
            if abgleich and s >= ABGLEICH_AB_SAISON:
                try:
                    abw = providers.sportschau_abgleich(s, ok, *abgleich, log=log)
                except Exception as e:
                    abw = []
                    log(f"  Hinweis: Abgleich {cfg['shortcut']}/{s} – {e}")
                if abw:
                    melde(f"### PRUEFEN: {cfg['shortcut']}/{s} weicht von Sportschau ab")
                    melde("| Spiel | Feld | OpenLigaDB | Sportschau |")
                    melde("| --- | --- | --- | --- |")
                for mid, art, ist, soll in abw:
                    log(f"  PRUEFEN: {mid} {art} – OpenLigaDB {ist}, Sportschau {soll}")
                    melde(f"| {mid} | {art} | {ist} | {soll} |")
                if not abw:
                    log(f"  {cfg['shortcut']}/{s}: mit Sportschau abgeglichen, keine Abweichung")

            gefunden += ok
            time.sleep(0.5)

    for tag in espn_tage:
        for sl, wettbewerb in ESPN_SLUGS:
            try:
                treffer = providers.espn(sl, tag, "women", competition=wettbewerb)
            except Exception as e:
                log(f"  Hinweis: ESPN {sl}/{tag} – {e}")
                continue
            if treffer:
                log(f"  ESPN {sl} {tag}: {len(treffer)} Spiele")
            gefunden += treffer
            time.sleep(0.3)

    # Der DFB-Pokal der Frauen kommt sonst nirgends her: OpenLigaDB fuehrt
    # ihn nicht, ESPN kennt keine deutsche Frauenliga, und eintracht-archiv.de
    # traegt erst Tage spaeter nach. Das Datencenter ist hier deshalb
    # Primaerquelle und legt die Spiele an - anders als weiter unten, wo es
    # nur Torschuetzen zu bereits bekannten Partien ergaenzt.
    for s in saisons:
        if s < DFB_AB_SAISON:
            continue
        for (competition, gender) in providers.DFB_PRIMAERQUELLEN:
            try:
                gefunden += providers.dfb_spiele(s, competition, gender, log=log)
            except Exception as e:
                log(f"  Hinweis: DFB-Spielplan/{competition}/{gender}/{s} "
                    f"nicht nutzbar – {e}")

    # Quellenlinks zuletzt: Welche Spiele noch keinen haben, steht erst fest,
    # wenn die Ergebnisse dieses Laufs beruecksichtigt sind. Der Probe-Merge
    # nutzt dieselbe upsert-Semantik wie der echte weiter unten, damit die
    # Vorauswahl nicht auf einer eigenen, abweichenden Regel beruht.
    # prune_moved bleibt aus: Hier wird nichts geschrieben, und das
    # Entfernen verschobener Platzhalter gehoert in den echten Merge.
    if seed is not None:
        vorschau, _ = merge(seed, gefunden, prune_moved=False)
        for s in saisons:
            if s < SPORTSCHAU_TORE_AB_SAISON:
                continue
            kandidaten, unvollstaendig = torluecken(vorschau, s, "bundesliga", "women")
            if unvollstaendig:
                # Der Upsert ruehrt eine vorhandene, benannte Torliste nicht
                # an - auch keine halbe. Das ist nur zu melden.
                log(f"  PRUEFEN: unvollstaendige Torlisten, die automatisch "
                    f"nicht gefuellt werden: {', '.join(unvollstaendig)}")
            if not kandidaten:
                continue
            log(f"  {len(kandidaten)} Spiele ohne oder mit unklarer Torliste "
                f"(bundesliga/women {s})")
            try:
                gefunden += providers.sportschau_torschuetzinnen(
                    s, kandidaten, "bundesliga", "women", log=log,
                    max_spiele=SPORTSCHAU_MAX_SPIELE)
            except Exception as e:
                # Eine ausgefallene Quelle ist ein Ergebnis ohne Namen, kein
                # kaputter Seed.
                log(f"  Hinweis: Sportschau-Torschuetzinnen/{s} nicht nutzbar – {e}")
        if archiv:
            for s in saisons:
                kandidaten = archivluecken(vorschau, s)
                if not kandidaten:
                    continue
                log(f"  {len(kandidaten)} gespielte Partien ohne Quellenlink "
                    f"(Saison {s})")
                try:
                    gefunden += providers.archiv_links(
                        kandidaten, log=log,
                        max_pruefungen=ARCHIV_MAX_PRUEFUNGEN)
                except Exception as e:
                    # Eine ausgefallene Zweitquelle ist ein fehlender Link,
                    # kein kaputter Seed.
                    log(f"  Hinweis: eintracht-archiv/{s} nicht nutzbar – {e}")
    return gefunden


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", default="data/seed_matches.json")
    ap.add_argument("--out-dir", default="data")
    ap.add_argument("--window-days", type=int, default=120)
    ap.add_argument("--espn-back", type=int, default=3)
    ap.add_argument("--espn-forward", type=int, default=2)
    ap.add_argument("--full-backfill", action="store_true",
                    help="alle Saisons ab first statt nur der laufenden")
    ap.add_argument("--offline-fixture",
                    help="statt der APIs diese JSON-Datei als Quelle nutzen (Tests)")
    ap.add_argument("--archiv-links", action="store_true",
                    help="fehlende Quellenlinks auf eintracht-archiv.de suchen "
                         "(kostet eine Anfrage je offenem Spiel - im Workflow "
                         "nur am 1. und 15.)")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    zeilen = []
    def log(s):
        print(s)
        zeilen.append(s)

    doc = json.load(open(args.seed, encoding="utf-8"))
    seed = doc["matches"]
    log(f"Seed geladen: {len(seed)} Spiele, Hash {content_hash(seed)}")

    vorher_fehler, _ = validate(seed)
    if vorher_fehler:
        log(f"ABBRUCH: Der vorhandene Seed ist bereits fehlerhaft ({len(vorher_fehler)}).")
        for e in vorher_fehler[:5]:
            log(f"  {e}")
        return 1

    if args.offline_fixture:
        gefunden = json.load(open(args.offline_fixture, encoding="utf-8"))
        log(f"Fixture: {len(gefunden)} Spiele (keine Netzabfrage)")
    else:
        laufend = aktuelle_saison()
        saisons = (list(range(2003, laufend + 1)) if args.full_backfill else [laufend])
        heute = date.today()
        espn_tage = [heute + timedelta(days=d)
                     for d in range(-args.espn_back, args.espn_forward + 1)]
        log(f"Quellen: Saisons {saisons[0]}–{saisons[-1]}, "
            f"ESPN {espn_tage[0]}–{espn_tage[-1]}")
        gefunden = sammle(saisons, espn_tage, log, seed,
                          archiv=args.archiv_links)

    log(f"Insgesamt {len(gefunden)} Datensaetze von den Quellen")

    neu, stats = merge(seed, gefunden)
    log(f"Merge: {dict(stats)}")

    # --- Schutzschranken (Regel 4) ---
    fehler, warnungen = validate(neu)
    if fehler:
        log(f"ABBRUCH: {len(fehler)} Validierungsfehler nach dem Merge.")
        for e in fehler[:10]:
            log(f"  {e}")
        return 1
    if len(neu) < len(seed) - 5:
        log(f"ABBRUCH: Spielzahl faellt von {len(seed)} auf {len(neu)}.")
        return 1

    # --- Blosse Nachnamen aus dem Bestand ausschreiben ---
    # Vor Wikidata, weil dort nur abgekuerzte Namen gesucht werden. Ein
    # ausgeschriebener Name haelt ueber spaetere Laeufe: seedkit.upsert()
    # behandelt den Nachnamen allein als schwaechere Schreibweise.
    nn_korrekturen = schreibe_nachnamen_aus(neu)
    if nn_korrekturen:
        fehler, warnungen = validate(neu)
        if fehler:
            log(f"ABBRUCH: {len(fehler)} Validierungsfehler nach der Nachnamen-Aufloesung.")
            for e in fehler[:10]:
                log(f"  {e}")
            return 1
        stats["Namen aus dem Bestand"] += len(nn_korrekturen)
        melde("### Torschuetzennamen aus dem Bestand ausgeschrieben")
        melde("| Spiel | Nachname | Bestand |")
        melde("| --- | --- | --- |")
        for mid, alt, voll in nn_korrekturen:
            log(f"  Bestand {mid}: {alt} → {voll}")
            melde(f"| {mid} | {alt} | {voll} |")

    # --- Abgekuerzte Torschuetzennamen ueber Wikidata ausschreiben ---
    # Laeuft auf dem fertig gemergten Bestand: Was providers.loese_abkuerzung()
    # nicht aus dem Seed aufloesen konnte, fragt wikidata_namen bei Wikidata
    # nach. Ein ausgeschriebener Name haelt ueber spaetere Laeufe, weil upsert()
    # eine Torliste mit weniger Abkuerzungen nicht durch eine mit mehr ersetzt
    # (ausser bei unbeendeten Spielen, die ohnehin jedes Mal neu geladen und
    # neu aufgeloest werden).
    #
    # Wie jede Zusatzquelle: ein Ausfall ist ein Hinweis, kein Abbruch.
    if not args.offline_fixture:
        try:
            wd_korrekturen, wd_offen = wikidata_namen.schreibe_aus(
                wikidata_kandidaten(neu), wikidata_namen.Aufloeser(), log)
        except Exception as e:
            log(f"  Hinweis: Namensaufloesung ueber Wikidata nicht moeglich – {e}")
            wd_korrekturen, wd_offen = [], []
        if wd_korrekturen:
            # Erneut validieren: Die Namen haben Torlisten veraendert.
            fehler, warnungen = validate(neu)
            if fehler:
                log(f"ABBRUCH: {len(fehler)} Validierungsfehler nach der Wikidata-Aufloesung.")
                for e in fehler[:10]:
                    log(f"  {e}")
                return 1
            stats["Namen nach Wikidata"] += len(wd_korrekturen)
            melde("### Torschuetzennamen ueber Wikidata ausgeschrieben")
            melde("| Spiel | abgekuerzt | Wikidata |")
            melde("| --- | --- | --- |")
            for mid, alt, neu_name in wd_korrekturen:
                melde(f"| {mid} | {alt} | {neu_name} |")
        if wd_offen:
            log(f"  {len(wd_offen)} Namen bleiben abgekuerzt (Gruende oben, PRUEFEN)")

    # Vergleich ueber die vollstaendig serialisierte Datei, NICHT ueber
    # content_hash: Der deckt nur id, Ergebnis, Toranzahl, Notiz,
    # Geschlecht und Torschuetzen mit Minute ab (so ist er in MatchStore
    # definiert und muss es bleiben,
    # damit die App denselben Wert berechnet). Terminverschiebungen,
    # praezisierte Anstosszeiten, Spieltagsnummern und Halbzeitstaende
    # aendern ihn nicht - genau die Faelle also, die zu Saisonbeginn am
    # haeufigsten sind. Mit content_hash als Abbruchkriterium haette die
    # Action solche Aktualisierungen nie committet.
    vorher_datei = canon_dump(seed)
    nachher_datei = canon_dump(neu)
    if vorher_datei == nachher_datei:
        log("Keine inhaltliche Aenderung – kein Commit.")
        _setze_output(changed="false", summary="keine Aenderung")
        return 0
    if content_hash(neu) == content_hash(seed):
        log("Hinweis: Aenderungen betreffen nur Felder ausserhalb des "
            "contentHash (Termine, Spieltage, Halbzeit). Die App loest damit "
            "keinen Seed-Re-Import aus – das Fenster liefert sie trotzdem aus.")

    if args.dry_run:
        log("--dry-run: nichts geschrieben.")
        return 0

    os.makedirs(args.out_dir, exist_ok=True)
    version = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M")

    with open(os.path.join(args.out_dir, "seed_matches.json"), "w", encoding="utf-8") as f:
        f.write(canon_dump(neu) + "\n")

    kompakt = json.dumps({"matches": [{k: m.get(k) for k in MATCH_FIELDS} for m in neu]},
                         ensure_ascii=False, separators=(",", ":")).encode()
    _gz(os.path.join(args.out_dir, "seed_matches.json.gz"), kompakt)

    grenze = (date.today() - timedelta(days=args.window_days)).isoformat()
    fenster = [m for m in neu if m["date"][:10] >= grenze]
    fenster_bytes = json.dumps(
        {"schema": 1, "version": version, "windowFrom": grenze,
         "matches": [{k: m.get(k) for k in MATCH_FIELDS} for m in fenster]},
        ensure_ascii=False, separators=(",", ":")).encode()
    _gz(os.path.join(args.out_dir, "window.json.gz"), fenster_bytes)

    manifest = {
        "schema": 1,
        "version": version,
        "generated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "matchCount": len(neu),
        "contentHash": content_hash(neu),
        "window": {"url": "window.json.gz", "from": grenze,
                   "bytes": _size(os.path.join(args.out_dir, "window.json.gz")),
                   "sha256": hashlib.sha256(fenster_bytes).hexdigest()},
        "full": {"url": "seed_matches.json.gz",
                 "bytes": _size(os.path.join(args.out_dir, "seed_matches.json.gz")),
                 "sha256": hashlib.sha256(kompakt).hexdigest()},
        "minSupportedBundle": "2026-01-01",
    }
    with open(os.path.join(args.out_dir, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
        f.write("\n")

    log(f"Artefakte: seed_matches.json ({len(neu)} Spiele), "
        f"window.json.gz ({manifest['window']['bytes']} B, {len(fenster)} Spiele), "
        f"seed_matches.json.gz ({manifest['full']['bytes']} B)")
    if warnungen:
        log(f"{len(warnungen)} Warnungen (kein Abbruch)")

    teile = [f"{v} {k}" for k, v in sorted(stats.items()) if k != "unveraendert"]
    _setze_output(changed="true", summary=", ".join(teile) or "aktualisiert")
    return 0


def _gz(pfad, daten):
    with gzip.GzipFile(pfad, "wb", compresslevel=9, mtime=0) as f:
        f.write(daten)


def _size(p):
    return os.path.getsize(p)


def _setze_output(**kv):
    ziel = os.environ.get("GITHUB_OUTPUT")
    if not ziel:
        return
    with open(ziel, "a", encoding="utf-8") as f:
        for k, v in kv.items():
            f.write(f"{k}={v}\n")


if __name__ == "__main__":
    sys.exit(main())
