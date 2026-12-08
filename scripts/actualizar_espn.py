#!/usr/bin/env python3
"""Lee ESPN y deja un JSON por liga en el directorio indicado (por defecto ./pizarra-datos).
Uso: python3 scripts/actualizar_espn.py data
Deja data/<liga>.json y data/ligas.json (todas juntas), que es lo que lee la app."""
import json, sys, os, datetime, concurrent.futures as cf, urllib.request

API = "https://site.api.espn.com/apis"
LEAGUES = [("eng.1", "Premier League"), ("esp.1", "LaLiga"), ("ita.1", "Serie A"), ("ger.1", "Bundesliga"),
           ("fra.1", "Ligue 1"), ("ned.1", "Eredivisie"), ("por.1", "Primeira Liga"), ("bel.1", "Pro League (Bélgica)"),
           ("tur.1", "Süper Lig"), ("sco.1", "Premiership (Escocia)"),
           ("uefa.champions", "Champions League"), ("uefa.europa", "Europa League"), ("uefa.europa.conf", "Conference League"),
           ("col.1", "Liga BetPlay (Colombia)")]
OUT = sys.argv[1] if len(sys.argv) > 1 else "pizarra-datos"
CACHE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "historial")
_NOW = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None) - datetime.timedelta(hours=5)  # hora de Bogotá
TODAY = _NOW.strftime("%Y%m%d")
DIAS = int(os.environ.get("PIZARRA_DIAS", "3"))  # hoy y los días siguientes
DAYS = [(_NOW + datetime.timedelta(days=i)).strftime("%Y%m%d") for i in range(DIAS)]
ROSTER_CACHE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "plantillas")


def get(url):
    for _ in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=30) as r:
                return json.loads(r.read().decode("utf-8"))
        except Exception as e:  # noqa
            err = e
    raise err


def pick(x):
    if not x:
        return None
    return (x.get("close") or {}).get("odds") or (x.get("open") or {}).get("odds")


def c_scoreboard(j, lg):
    out = []
    for ev in j.get("events", []):
        c = ev["competitions"][0]
        st = ev.get("status") or c.get("status")

        def side(ha):
            t = next((x for x in c["competitors"] if x.get("homeAway") == ha), {})
            tm = t.get("team", {})
            s = {x["name"]: x.get("displayValue") for x in t.get("statistics", [])}
            yc = sum(1 for d in c.get("details") or [] if d.get("yellowCard") and (d.get("team") or {}).get("id") == tm.get("id"))
            rc = sum(1 for d in c.get("details") or [] if d.get("redCard") and (d.get("team") or {}).get("id") == tm.get("id"))
            return {"id": tm.get("id"), "name": tm.get("shortDisplayName") or tm.get("displayName"), "full": tm.get("displayName"),
                    "abbr": tm.get("abbreviation"), "color": tm.get("color"), "logo": tm.get("logo"), "score": t.get("score"), "form": t.get("form") or "",
                    "stats": {"shots": s.get("totalShots"), "sog": s.get("shotsOnTarget"), "poss": s.get("possessionPct"),
                              "corners": s.get("wonCorners"), "fouls": s.get("foulsCommitted"), "yc": yc, "rc": rc}}
        odds = None
        o = (c.get("odds") or [None])[0]
        if o:
            ml = o.get("moneyline") or {}
            tot = o.get("total") or {}
            odds = {"h": pick(ml.get("home")), "d": pick(ml.get("draw")), "a": pick(ml.get("away")), "ou": o.get("overUnder"),
                    "over": pick(tot.get("over")), "under": pick(tot.get("under")), "prov": (o.get("provider") or {}).get("name")}
        out.append({"id": ev["id"], "lg": lg, "date": ev["date"], "state": st["type"]["state"], "clock": st.get("displayClock"),
                    "period": st.get("period"), "detail": st["type"].get("shortDetail"), "done": bool(st["type"].get("completed")),
                    "home": side("home"), "away": side("away"), "odds": odds})
    return out


def c_standings(j):
    out = {}

    def walk(n):
        if isinstance(n, dict):
            ents = (n.get("standings") or {}).get("entries")
            for e in ents or []:
                s = {x["name"]: x.get("value") for x in e.get("stats", [])}
                old = out.get(e["team"]["id"])
                if old and old["gp"] >= (s.get("gamesPlayed") or 0):
                    continue  # varias tablas (p. ej. Colombia: todos contra todos y cuadrangulares): se queda la de más partidos
                out[e["team"]["id"]] = {"gp": s.get("gamesPlayed") or 0, "gf": s.get("pointsFor") or 0, "ga": s.get("pointsAgainst") or 0,
                                        "pts": s.get("points"), "rank": s.get("rank")}
            for ch in n.get("children") or []:
                walk(ch)
    walk(j)
    return out


def c_roster(j):
    lst = j.get("athletes") or []
    if lst and "items" in lst[0]:
        lst = [a for g in lst for a in g.get("items", [])]
    rows = []
    for a in lst:
        s = {}
        for cat in (((a.get("statistics") or {}).get("splits") or {}).get("categories") or []):
            for x in cat.get("stats", []):
                s[x["name"]] = x.get("value")
        apps = s.get("appearances") or 0
        if not apps:
            continue
        rows.append([a["id"], a.get("displayName"), (a.get("position") or {}).get("abbreviation", ""), int(apps), int(s.get("subIns") or 0),
                     int(s.get("totalShots") or 0), int(s.get("shotsOnTarget") or 0), int(s.get("totalGoals") or 0), 1 if a.get("injuries") else 0])
    return rows


def c_summary(j):
    out = {}
    for r in j.get("rosters") or []:
        for p in r.get("roster") or []:
            s = {x["name"]: x.get("value") for x in p.get("stats", [])}
            if s.get("appearances"):
                out[p["athlete"]["id"]] = [int(s.get("totalShots") or 0), int(s.get("shotsOnTarget") or 0), int(s.get("totalGoals") or 0)]
    return out


def c_history(j):
    """Partidos terminados de un día: córners, faltas, tarjetas y goles por lado."""
    rows = []
    for ev in j.get("events", []):
        if not ev["status"]["type"].get("completed"):
            continue
        c = ev["competitions"][0]
        t = {x.get("homeAway"): x for x in c["competitors"]}
        if "home" not in t or "away" not in t:
            continue
        r = {"date": ev["date"]}
        for ha, k in (("home", "h"), ("away", "a")):
            x = t[ha]; tid = x["team"]["id"]
            s = {y["name"]: y.get("displayValue") for y in x.get("statistics", [])}
            num = lambda v: float(v) if v not in (None, "") else None
            r[k] = tid; r[k + "c"] = num(s.get("wonCorners")); r[k + "f"] = num(s.get("foulsCommitted"))
            r[k + "g"] = int(x.get("score") or 0)
            r[k + "y"] = sum(1 for d in c.get("details") or [] if d.get("yellowCard") and (d.get("team") or {}).get("id") == tid)
            r[k + "r"] = sum(1 for d in c.get("details") or [] if d.get("redCard") and (d.get("team") or {}).get("id") == tid)
        rows.append(r)
    return rows


def cal_days(calendar):
    """Días de la temporada. Las ligas traen la lista de fechas; las copas (Champions, etc.)
    solo traen las fases, así que se recorre cada día desde el inicio de la primera fase."""
    days = {x[:10].replace("-", "") for x in calendar if isinstance(x, str)}
    starts = [e.get("startDate") for c in calendar if isinstance(c, dict) for e in (c.get("entries") or [c])]
    starts = [x for x in starts if isinstance(x, str)]
    if starts:
        d = datetime.datetime.strptime(min(starts)[:10], "%Y-%m-%d")
        while d.strftime("%Y%m%d") < TODAY:
            days.add(d.strftime("%Y%m%d")); d += datetime.timedelta(days=1)
    return sorted(x for x in days if x < TODAY)


def history(lg, calendar):
    """Lee (y guarda en caché) los días ya jugados de la temporada."""
    d = os.path.join(CACHE, lg); os.makedirs(d, exist_ok=True)
    days = cal_days(calendar)
    out = []

    def one(day):
        f = os.path.join(d, day + ".json")
        if os.path.exists(f):
            with open(f) as fh:
                return json.load(fh)
        j = get(f"{API}/site/v2/sports/soccer/{lg}/scoreboard?dates={day}")
        rows = c_history(j)
        if all(e["status"]["type"].get("completed") or e["status"]["type"].get("state") == "post" for e in j.get("events", [])):
            with open(f, "w") as fh:
                json.dump(rows, fh)
        return rows
    with cf.ThreadPoolExecutor(8) as ex:
        for rows in ex.map(one, days):
            out.extend(rows)
    return out


def team_stats(rows, tid, n=10):
    games = sorted([r for r in rows if tid in (r["h"], r["a"])], key=lambda r: r["date"])[-n:]
    acc = {"n": 0, "cf": 0, "ca": 0, "ff": 0, "fa": 0, "yf": 0, "ya": 0, "rf": 0, "ra": 0, "gf": 0, "ga": 0, "nc": 0, "nf": 0}
    for r in games:
        me, op = ("h", "a") if r["h"] == tid else ("a", "h")
        acc["n"] += 1
        if r[me + "c"] is not None and r[op + "c"] is not None:
            acc["nc"] += 1; acc["cf"] += r[me + "c"]; acc["ca"] += r[op + "c"]
        if r[me + "f"] is not None and r[op + "f"] is not None:
            acc["nf"] += 1; acc["ff"] += r[me + "f"]; acc["fa"] += r[op + "f"]
        acc["yf"] += r[me + "y"]; acc["ya"] += r[op + "y"]; acc["rf"] += r[me + "r"]; acc["ra"] += r[op + "r"]
        acc["gf"] += r[me + "g"]; acc["ga"] += r[op + "g"]
    return acc


def roster(lg, t, fresh):
    """Plantilla del equipo; se pide de nuevo una vez al día o si juega hoy."""
    f = os.path.join(ROSTER_CACHE, lg, t + ".json")
    if not fresh and os.path.exists(f):
        try:
            with open(f) as fh:
                c = json.load(fh)
            if c.get("day") == TODAY:
                return c["rows"]
        except Exception:  # noqa
            pass
    rows = c_roster(get(f"{API}/site/v2/sports/soccer/{lg}/teams/{t}/roster"))
    os.makedirs(os.path.dirname(f), exist_ok=True)
    with open(f, "w") as fh:
        json.dump({"day": TODAY, "rows": rows}, fh, separators=(",", ":"))
    return rows


def league(lg, name):
    sb = get(f"{API}/site/v2/sports/soccer/{lg}/scoreboard?dates={TODAY}")
    matches = c_scoreboard(sb, lg)
    seen = {m["id"] for m in matches}
    for d in DAYS[1:]:
        for m in c_scoreboard(get(f"{API}/site/v2/sports/soccer/{lg}/scoreboard?dates={d}"), lg):
            if m["id"] not in seen:
                seen.add(m["id"]); matches.append(m)
    doc = {"lg": lg, "name": name, "date": TODAY, "days": DAYS, "updatedAt": datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None).isoformat(timespec="seconds") + "Z",
           "matches": matches, "standings": {}, "rosters": {}, "live": {}}
    if not matches:
        return doc
    doc["standings"] = c_standings(get(f"{API}/v2/sports/soccer/{lg}/standings"))
    cal = ((sb.get("leagues") or [{}])[0]).get("calendar") or []
    try:
        hist = history(lg, cal)
        all_teams = {m[s]["id"] for m in matches for s in ("home", "away")}
        doc["teamStats"] = {t: team_stats(hist, t) for t in all_teams}
    except Exception as e:  # noqa
        print(f"{lg}: historial no disponible ({e})")
        doc["teamStats"] = {}
    teams = {m[s]["id"] for m in matches for s in ("home", "away") if m["state"] != "post"}
    playing = {m[s]["id"] for m in matches for s in ("home", "away") if m["state"] == "in"}
    with cf.ThreadPoolExecutor(6) as ex:
        doc["rosters"] = dict(zip(teams, ex.map(lambda t: roster(lg, t, t in playing), teams)))
        played = [m["id"] for m in matches if m["state"] != "pre"]
        doc["live"] = dict(zip(played, ex.map(lambda i: c_summary(get(f"{API}/site/v2/sports/soccer/{lg}/summary?event={i}")), played)))
    return doc


def main():
    os.makedirs(OUT, exist_ok=True)
    with cf.ThreadPoolExecutor(5) as ex:
        futs = {ex.submit(league, lg, nm): lg for lg, nm in LEAGUES}
        for f, lg in futs.items():
            try:
                doc = f.result()
            except Exception as e:  # noqa
                print(f"{lg}: ERROR {e}")
                continue
            path = os.path.join(OUT, lg + ".json")
            with open(path, "w") as fh:
                json.dump(doc, fh, ensure_ascii=False, separators=(",", ":"))
            print(f"{lg}: {len(doc['matches'])} partidos, {os.path.getsize(path)} bytes -> {path}")
    ligas = []
    for lg, _ in LEAGUES:
        p = os.path.join(OUT, lg + ".json")
        if os.path.exists(p):
            with open(p) as fh:
                ligas.append(json.load(fh))
    with open(os.path.join(OUT, "ligas.json"), "w") as fh:
        json.dump({"updatedAt": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"), "ligas": ligas}, fh, ensure_ascii=False, separators=(",", ":"))


main()
