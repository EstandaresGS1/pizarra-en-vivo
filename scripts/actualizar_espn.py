#!/usr/bin/env python3
"""Lee ESPN y deja un JSON por competición en el directorio indicado (por defecto ./pizarra-datos).
Uso: python3 scripts/actualizar_espn.py data
Deja data/<código>.json y data/ligas.json (todas juntas), que es lo que lee la app.
Los partidos salen de soccer/all: una consulta por día trae los de todas las competiciones a la vez;
las que se muestran están en scripts/competiciones.py."""
import json, sys, os, datetime, time, concurrent.futures as cf, urllib.request

from competiciones import CODIGOS, INFO, POR_ID, SOLO_HISTORIAL

API = "https://site.api.espn.com/apis"
OUT = sys.argv[1] if len(sys.argv) > 1 else "pizarra-datos"
CACHE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "historial")
DIAS_HISTORIAL = int(os.environ.get("PIZARRA_DIAS_HISTORIAL", "150"))  # alcanza para los últimos 10 partidos de cada equipo
_NOW = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None) - datetime.timedelta(hours=5)  # hora de Bogotá
TODAY = _NOW.strftime("%Y%m%d")
DIAS = int(os.environ.get("PIZARRA_DIAS", "5"))  # hoy y los días siguientes
DAYS = [(_NOW + datetime.timedelta(days=i)).strftime("%Y%m%d") for i in range(DIAS)]
ROSTER_CACHE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "plantillas")


def get(url):
    for i in range(3):
        if i:
            time.sleep(i)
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


def by_comp(j):
    """Agrupa los partidos de soccer/all por competición (el uid trae el id: s:600~l:<id>~e:<partido>)."""
    out = {}
    for ev in j.get("events") or []:
        lid = next((x[2:] for x in (ev.get("uid") or "").split("~") if x.startswith("l:")), None)
        lg = POR_ID.get(lid) or SOLO_HISTORIAL.get(lid)
        if lg:
            out.setdefault(lg, []).append(ev)
    return out


def day_feed(day):
    return by_comp(get(f"{API}/site/v2/sports/soccer/all/scoreboard?dates={day}&limit=1000"))


def c_scoreboard(events, lg):
    out = []
    for ev in events:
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


def c_history(events):
    """Partidos terminados de un día: córners, faltas, tarjetas y goles por lado."""
    rows = []
    for ev in events:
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
        if not (r["hf"] or r["af"]):  # sin faltas = ESPN no registró las estadísticas de este partido: no son ceros reales
            r.update({k: None for k in ("hc", "ac", "hf", "af", "hy", "ay", "hr", "ar")})
        rows.append(r)
    return rows


def history():
    """Partidos terminados de los últimos DIAS_HISTORIAL días, por competición: {código: [partidos]}.
    Cada día se guarda en data/historial/<día>.json y no se vuelve a pedir."""
    os.makedirs(CACHE, exist_ok=True)
    ago = lambda i: (_NOW - datetime.timedelta(days=i)).strftime("%Y%m%d")  # noqa
    days = [ago(i) for i in range(DIAS_HISTORIAL, 0, -1)]

    def one(day):
        f = os.path.join(CACHE, day + ".json")
        if os.path.exists(f):
            with open(f) as fh:
                return json.load(fh)
        try:
            feed = day_feed(day)
        except Exception as e:  # noqa
            print(f"historial {day}: no disponible ({e})")
            return {}
        rows = {lg: r for lg, r in ((lg, c_history(evs)) for lg, evs in sorted(feed.items())) if r}
        closed = all(e["status"]["type"].get("completed") or e["status"]["type"].get("state") == "post" for evs in feed.values() for e in evs)
        if closed or day < ago(3):  # un partido aplazado puede quedar "por jugar" para siempre: a los 3 días se cierra igual
            with open(f, "w") as fh:
                json.dump(rows, fh, separators=(",", ":"))
        return rows
    out = {}
    with cf.ThreadPoolExecutor(8) as ex:
        for rows in ex.map(one, days):
            for lg, r in rows.items():
                out.setdefault(lg, []).extend(r)
    for f in os.listdir(CACHE):  # días que ya no se usan
        if f.endswith(".json") and f[:-5] < days[0]:
            os.remove(os.path.join(CACHE, f))
    return out


def team_stats(rows, tid, n=10):
    games = sorted([r for r in rows if tid in (r["h"], r["a"])], key=lambda r: r["date"])[-n:]
    acc = {"n": 0, "cf": 0, "ca": 0, "ff": 0, "fa": 0, "yf": 0, "ya": 0, "rf": 0, "ra": 0, "gf": 0, "ga": 0, "nc": 0, "nf": 0, "nk": 0}
    for r in games:
        me, op = ("h", "a") if r["h"] == tid else ("a", "h")
        acc["n"] += 1
        if r[me + "c"] is not None and r[op + "c"] is not None:
            acc["nc"] += 1; acc["cf"] += r[me + "c"]; acc["ca"] += r[op + "c"]
        if r[me + "f"] is not None and r[op + "f"] is not None:
            acc["nf"] += 1; acc["ff"] += r[me + "f"]; acc["fa"] += r[op + "f"]
        if r[me + "y"] is not None:
            acc["nk"] += 1; acc["yf"] += r[me + "y"]; acc["ya"] += r[op + "y"]; acc["rf"] += r[me + "r"]; acc["ra"] += r[op + "r"]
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


def league(lg, events, hist, all_hist):
    info = INFO[lg]
    doc = {"lg": lg, **info, "date": TODAY, "days": DAYS, "updatedAt": datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None).isoformat(timespec="seconds") + "Z",
           "matches": c_scoreboard(events, lg), "standings": {}, "rosters": {}, "live": {}, "teamStats": {}}
    matches = doc["matches"]
    if not matches:
        return doc

    def safe(what, fn, default):
        """Las competiciones chicas no siempre traen tabla, plantillas o detalle: se muestran igual sin eso."""
        try:
            return fn()
        except Exception as e:  # noqa
            print(f"{lg}: sin {what} ({e})")
            return default
    if info["tipo"] != "supercopa":
        doc["standings"] = safe("tabla", lambda: c_standings(get(f"{API}/v2/sports/soccer/{lg}/standings")), {})
    # en liga cuentan los partidos de esa liga; en copas, los últimos de cada equipo en cualquier competición
    rows = hist.get(lg, []) if info["tipo"] == "liga" else all_hist
    doc["teamStats"] = {t: team_stats(rows, t) for t in {m[s]["id"] for m in matches for s in ("home", "away")}}
    teams = {m[s]["id"] for m in matches for s in ("home", "away") if m["state"] != "post"}
    playing = {m[s]["id"] for m in matches for s in ("home", "away") if m["state"] == "in"}
    with cf.ThreadPoolExecutor(6) as ex:
        got = ex.map(lambda t: safe(f"plantilla {t}", lambda: roster(lg, t, t in playing), []), teams)
        doc["rosters"] = {t: r for t, r in zip(teams, got) if r}
        played = [m["id"] for m in matches if m["state"] != "pre"]
        doc["live"] = dict(zip(played, ex.map(lambda i: safe(f"detalle {i}", lambda: c_summary(get(f"{API}/site/v2/sports/soccer/{lg}/summary?event={i}")), {}), played)))
    return doc


def main():
    os.makedirs(OUT, exist_ok=True)
    events, seen = {lg: [] for lg in CODIGOS}, set()
    with cf.ThreadPoolExecutor(5) as ex:
        for feed in ex.map(day_feed, DAYS):  # si un día falla se detiene todo: es mejor conservar los datos anteriores
            for lg, evs in feed.items():
                for ev in evs:
                    if lg in events and ev["id"] not in seen:
                        seen.add(ev["id"]); events[lg].append(ev)
    hist = history()
    all_hist = [r for rows in hist.values() for r in rows]
    ligas = []
    with cf.ThreadPoolExecutor(5) as ex:
        futs = {lg: ex.submit(league, lg, events[lg], hist, all_hist) for lg in CODIGOS}
        for lg, f in futs.items():
            path = os.path.join(OUT, lg + ".json")
            try:
                doc = f.result()
            except Exception as e:  # noqa
                print(f"{lg}: ERROR {e}")
                if os.path.exists(path):
                    with open(path) as fh:
                        ligas.append(json.load(fh))
                continue
            with open(path, "w") as fh:
                json.dump(doc, fh, ensure_ascii=False, separators=(",", ":"))
            ligas.append(doc)
            if doc["matches"]:
                print(f"{lg}: {len(doc['matches'])} partidos, {os.path.getsize(path)} bytes -> {path}")
    with open(os.path.join(OUT, "ligas.json"), "w") as fh:
        json.dump({"updatedAt": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"), "ligas": ligas}, fh, ensure_ascii=False, separators=(",", ":"))
    print(f"Total: {sum(len(d['matches']) for d in ligas)} partidos en {sum(1 for d in ligas if d['matches'])} de {len(CODIGOS)} competiciones")


if __name__ == "__main__":
    main()
