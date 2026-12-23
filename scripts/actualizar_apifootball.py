#!/usr/bin/env python3
"""Lee API-Football (api-sports.io, con licencia) y deja data/<liga>.json y data/ligas.json
con el mismo formato que usa la app. Necesita la variable de entorno API_FOOTBALL_KEY.
Uso: python3 actualizar_apifootball.py [directorio_salida]

Consultas por corrida (aprox.): 1 de partidos del día + 2 por partido en juego.
Una vez al día por liga: tabla y lista de partidos jugados. Una vez al día por equipo que juega: plantilla.
Las estadísticas de partidos terminados se guardan en data/af-cache y no se vuelven a pedir."""
import json, sys, os, datetime, time, threading, concurrent.futures as cf, urllib.request, urllib.parse

from competiciones import INFO

API = "https://v3.football.api-sports.io"
KEY = os.environ.get("API_FOOTBALL_KEY", "").strip()
# código usado por la app -> (id de liga en API-Football, nombre)
LEAGUES = [("eng.1", 39, "Premier League"), ("esp.1", 140, "LaLiga"), ("ita.1", 135, "Serie A"), ("ger.1", 78, "Bundesliga"),
           ("fra.1", 61, "Ligue 1"), ("ned.1", 88, "Eredivisie"), ("por.1", 94, "Primeira Liga"), ("bel.1", 144, "Pro League (Bélgica)"),
           ("tur.1", 203, "Süper Lig"), ("sco.1", 179, "Premiership (Escocia)"),
           ("uefa.champions", 2, "Champions League"), ("uefa.europa", 3, "Europa League"), ("uefa.europa.conf", 848, "Conference League"),
           ("col.1", 239, "Liga BetPlay (Colombia)")]
CALENDAR_YEAR = {"col.1"}  # temporadas de enero a diciembre
OUT = sys.argv[1] if len(sys.argv) > 1 else "data"
CACHE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "af-cache")
NOW_BOG = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None) - datetime.timedelta(hours=5)  # hora de Bogotá
TODAY = NOW_BOG.strftime("%Y-%m-%d")
SEASON = NOW_BOG.year if NOW_BOG.month >= 7 else NOW_BOG.year - 1


def season(lg):
    return NOW_BOG.year if lg in CALENDAR_YEAR else SEASON
RESERVE = int(os.environ.get("AF_RESERVA", "300"))        # consultas diarias que se dejan libres
BACKFILL = int(os.environ.get("AF_RELLENO_MAX", "120"))   # máx. partidos viejos a completar por corrida

PRE = {"NS", "TBD", "PST"}
LIVE = {"1H", "HT", "2H", "ET", "BT", "P", "LIVE", "INT", "SUSP"}
DONE = {"FT", "AET", "PEN"}

_lock = threading.Lock()
_quota = {"left": None, "used": 0}


def get(path, **params):
    url = f"{API}/{path}?{urllib.parse.urlencode(params)}"
    err = None
    for i in range(3):
        try:
            req = urllib.request.Request(url, headers={"x-apisports-key": KEY, "User-Agent": "pizarra-en-vivo"})
            with urllib.request.urlopen(req, timeout=30) as r:
                left = r.headers.get("x-ratelimit-requests-remaining")
                j = json.loads(r.read().decode("utf-8"))
            with _lock:
                _quota["used"] += 1
                if left is not None and left.isdigit():
                    _quota["left"] = int(left)
            e = j.get("errors")
            if e:
                msg = json.dumps(e, ensure_ascii=False)
                if "rateLimit" in msg and i < 2:
                    time.sleep(6); err = RuntimeError(msg); continue
                raise RuntimeError(f"API-Football: {msg}")
            return j
        except RuntimeError:
            raise
        except Exception as e:  # noqa
            err = e; time.sleep(2)
    raise err


def spare():
    """True si queda cupo para consultas que no son urgentes."""
    left = _quota["left"]
    return left is None or left > RESERVE


def rjson(path, default=None):
    try:
        with open(path) as fh:
            return json.load(fh)
    except Exception:  # noqa
        return default


def wjson(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as fh:
        json.dump(data, fh, ensure_ascii=False, separators=(",", ":"))


def num(v):
    if v in (None, ""):
        return None
    try:
        f = float(str(v).replace("%", ""))
        return int(f) if f.is_integer() else f
    except ValueError:
        return None


def abbr(name):
    w = [x for x in (name or "").replace(".", " ").split() if x[:1].isalpha()]
    if len(w) >= 2 and len(w[0]) <= 3 and w[0].isupper():  # "PSV Eindhoven" -> PSV
        return w[0][:3]
    return (w[0][:3] if w else "").upper()


def c_stats(j):
    """/fixtures/statistics -> {team_id: {...}}"""
    out = {}
    for t in j.get("response") or []:
        s = {x.get("type"): x.get("value") for x in t.get("statistics") or []}
        out[str(t["team"]["id"])] = {"shots": num(s.get("Total Shots")), "sog": num(s.get("Shots on Goal")), "poss": num(s.get("Ball Possession")),
                                     "corners": num(s.get("Corner Kicks")), "fouls": num(s.get("Fouls")),
                                     "yc": int(num(s.get("Yellow Cards")) or 0), "rc": int(num(s.get("Red Cards")) or 0)}
    return out


def c_players(j):
    """/fixtures/players -> {player_id: [tiros, al arco, goles]}"""
    out = {}
    for t in j.get("response") or []:
        for p in t.get("players") or []:
            s = (p.get("statistics") or [{}])[0]
            if not (s.get("games") or {}).get("minutes"):
                continue
            sh = s.get("shots") or {}
            out[str(p["player"]["id"])] = [int(sh.get("total") or 0), int(sh.get("on") or 0), int((s.get("goals") or {}).get("total") or 0)]
    return out


def c_match(f, lg, stats):
    fx, st = f["fixture"], f["fixture"]["status"]
    short = st.get("short") or ""
    state = "pre" if short in PRE else "in" if short in LIVE else "post"
    el, ex = st.get("elapsed"), st.get("extra")
    clock = (f"{el}+{ex}'" if ex else f"{el}'") if el is not None and state == "in" else None
    detail = {"HT": "HT", "PST": "Aplazado", "CANC": "Cancelado", "ABD": "Suspendido", "SUSP": "Interrumpido"}.get(short, st.get("long") or short)

    def side(ha):
        t = f["teams"][ha]; tid = str(t["id"])
        s = stats.get(tid) or {}
        return {"id": tid, "name": t.get("name"), "full": t.get("name"), "abbr": abbr(t.get("name")), "color": None, "logo": t.get("logo"),
                "score": None if state == "pre" else str((f.get("goals") or {}).get(ha) or 0), "form": "",
                "stats": {k: s.get(k) for k in ("shots", "sog", "poss", "corners", "fouls", "yc", "rc")}}
    return {"id": str(fx["id"]), "lg": lg, "date": fx["date"], "state": state, "clock": clock,
            "period": 1 if short in ("1H", "HT") else 2 if state != "pre" else 0, "detail": detail, "done": short in DONE,
            "home": side("home"), "away": side("away"), "odds": None}


def c_standings(j):
    out = {}
    for lgr in j.get("response") or []:
        for group in (lgr.get("league") or {}).get("standings") or []:
            for e in group:
                tid = str(e["team"]["id"])
                a = e.get("all") or {}; g = a.get("goals") or {}
                if tid in out and out[tid]["gp"] >= (a.get("played") or 0):
                    continue  # varias tablas (p. ej. Colombia): se queda la de más partidos
                out[tid] = {"gp": a.get("played") or 0, "gf": g.get("for") or 0, "ga": g.get("against") or 0,
                            "pts": e.get("points"), "rank": e.get("rank"), "form": (e.get("form") or "")[-5:]}
    return out


def c_roster_page(j, tid, lid):
    rows = []
    for it in j.get("response") or []:
        p = it.get("player") or {}
        s = next((x for x in it.get("statistics") or [] if str((x.get("team") or {}).get("id")) == tid and (x.get("league") or {}).get("id") == lid), None)
        if not s:
            continue
        g = s.get("games") or {}
        apps = g.get("appearences") or g.get("appearances") or 0
        if not apps:
            continue
        pos = {"Goalkeeper": "G", "Defender": "D", "Midfielder": "M", "Attacker": "F"}.get(g.get("position"), "")
        sh = s.get("shots") or {}
        rows.append([str(p["id"]), p.get("name"), pos, int(apps), int((s.get("substitutes") or {}).get("in") or 0),
                     int(sh.get("total") or 0), int(sh.get("on") or 0), int((s.get("goals") or {}).get("total") or 0), 1 if p.get("injured") else 0])
    return rows


def roster(lg, lid, tid):
    f = os.path.join(CACHE, lg, "plantillas", tid + ".json")
    c = rjson(f)
    if c and c.get("day") == TODAY:
        return c["rows"]
    if c and not spare():
        return c["rows"]
    rows, page, total = [], 1, 1
    while page <= total and page <= 4:
        j = get("players", team=tid, season=season(lg), league=lid, page=page)
        rows += c_roster_page(j, tid, lid)
        total = (j.get("paging") or {}).get("total") or 1
        page += 1
    wjson(f, {"day": TODAY, "rows": rows})
    return rows


def season_fixtures(lg, lid):
    """Partidos de la temporada (se pide una vez al día por liga)."""
    f = os.path.join(CACHE, lg, "temporada.json")
    c = rjson(f)
    if c and (c.get("day") == TODAY or not spare()):
        return c["fx"]
    j = get("fixtures", league=lid, season=season(lg))
    fx = [{"id": str(x["fixture"]["id"]), "date": x["fixture"]["date"], "short": x["fixture"]["status"]["short"],
           "h": str(x["teams"]["home"]["id"]), "a": str(x["teams"]["away"]["id"]),
           "hg": (x.get("goals") or {}).get("home"), "ag": (x.get("goals") or {}).get("away")} for x in j.get("response") or []]
    wjson(f, {"day": TODAY, "fx": fx})
    return fx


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


def history(lg, lid, teams, done_today):
    """Últimos partidos de los equipos de hoy con córners, faltas y tarjetas."""
    sf = os.path.join(CACHE, lg, "estadisticas.json")
    cache = rjson(sf, {})
    cache.update(done_today)
    fx = [x for x in season_fixtures(lg, lid) if x["short"] in DONE]
    mine = sorted([x for x in fx if x["h"] in teams or x["a"] in teams], key=lambda x: x["date"], reverse=True)
    need, seen = [], {}
    for x in mine:  # los 10 más recientes de cada equipo
        for t in (x["h"], x["a"]):
            if t in teams:
                seen[t] = seen.get(t, 0) + 1
        if (seen.get(x["h"], 99) <= 10 or seen.get(x["a"], 99) <= 10) and x["id"] not in cache:
            need.append(x["id"])
    need = need[:BACKFILL] if spare() else []
    with cf.ThreadPoolExecutor(4) as ex:
        for fid, st in zip(need, ex.map(lambda i: c_stats(get("fixtures/statistics", fixture=i)), need)):
            cache[fid] = st
    wjson(sf, cache)
    rows = []
    for x in fx:
        st = cache.get(x["id"])
        if not st:
            continue
        H, A = st.get(x["h"]) or {}, st.get(x["a"]) or {}
        rows.append({"date": x["date"], "h": x["h"], "a": x["a"], "hg": int(x["hg"] or 0), "ag": int(x["ag"] or 0),
                     "hc": H.get("corners"), "ac": A.get("corners"), "hf": H.get("fouls"), "af": A.get("fouls"),
                     "hy": H.get("yc") or 0, "ay": A.get("yc") or 0, "hr": H.get("rc") or 0, "ar": A.get("rc") or 0})
    return rows


def league(lg, lid, name, fixtures):
    doc = {"lg": lg, **INFO[lg], "name": name, "date": TODAY.replace("-", ""), "source": "API-Football",
           "updatedAt": datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None).isoformat(timespec="seconds") + "Z",
           "matches": [], "standings": {}, "rosters": {}, "live": {}, "teamStats": {}}
    if not fixtures:
        return doc
    day = os.path.join(CACHE, lg, "hoy", TODAY)
    played = [f for f in fixtures if (f["fixture"]["status"]["short"] in LIVE or f["fixture"]["status"]["short"] in DONE)]
    stats, live, done_today = {}, {}, {}

    def one(f):
        fid = str(f["fixture"]["id"]); finished = f["fixture"]["status"]["short"] in DONE
        p = os.path.join(day, fid + ".json")
        c = rjson(p) if finished else None
        if c:
            return fid, c["st"], c["pl"], finished
        st = c_stats(get("fixtures/statistics", fixture=fid))
        pl = c_players(get("fixtures/players", fixture=fid))
        if finished:
            wjson(p, {"st": st, "pl": pl})
        return fid, st, pl, finished
    with cf.ThreadPoolExecutor(4) as ex:
        for fid, st, pl, finished in ex.map(one, played):
            stats[fid] = st; live[fid] = pl
            if finished:
                done_today[fid] = st
    doc["matches"] = [c_match(f, lg, stats.get(str(f["fixture"]["id"]), {})) for f in fixtures]
    doc["live"] = live
    sp = os.path.join(CACHE, lg, "tabla.json"); c = rjson(sp)
    if c and (c.get("day") == TODAY and c.get("n") == len(done_today) or not spare()):
        doc["standings"] = c["st"]
    else:
        doc["standings"] = c_standings(get("standings", league=lid, season=season(lg)))
        wjson(sp, {"day": TODAY, "n": len(done_today), "st": doc["standings"]})
    for m in doc["matches"]:
        for s in ("home", "away"):
            m[s]["form"] = (doc["standings"].get(m[s]["id"]) or {}).get("form", "")
    teams = {m[s]["id"] for m in doc["matches"] for s in ("home", "away")}
    try:
        hist = history(lg, lid, teams, done_today)
        doc["teamStats"] = {t: team_stats(hist, t) for t in teams}
    except Exception as e:  # noqa
        print(f"{lg}: historial no disponible ({e})")
    pending = sorted({m[s]["id"] for m in doc["matches"] for s in ("home", "away") if m["state"] != "post"})
    with cf.ThreadPoolExecutor(4) as ex:
        doc["rosters"] = dict(zip(pending, ex.map(lambda t: roster(lg, lid, t), pending)))
    return doc


def prune():
    """Borra las carpetas de días anteriores (partidos de hoy ya guardados en estadisticas.json)."""
    for lg, _, _ in LEAGUES:
        d = os.path.join(CACHE, lg, "hoy")
        for x in os.listdir(d) if os.path.isdir(d) else []:
            if x < (NOW_BOG - datetime.timedelta(days=2)).strftime("%Y-%m-%d"):
                p = os.path.join(d, x)
                for f in os.listdir(p):
                    os.remove(os.path.join(p, f))
                os.rmdir(p)


def main():
    if not KEY:
        sys.exit("Falta la variable API_FOOTBALL_KEY.")
    os.makedirs(OUT, exist_ok=True)
    day = get("fixtures", date=TODAY, timezone="America/Bogota")
    by_lid = {}
    for f in day.get("response") or []:
        lgi = f.get("league") or {}
        by_lid.setdefault(lgi.get("id"), []).append(f)
    ok = 0
    for lg, lid, name in LEAGUES:  # en serie: el cupo por minuto es limitado
        try:
            doc = league(lg, lid, name, sorted(by_lid.get(lid, []), key=lambda f: f["fixture"]["date"]))
        except Exception as e:  # noqa
            print(f"{lg}: ERROR {e}")
            continue
        ok += 1
        wjson(os.path.join(OUT, lg + ".json"), doc)
        print(f"{lg}: {len(doc['matches'])} partidos")
    prune()
    ligas = [d for d in (rjson(os.path.join(OUT, lg + ".json")) for lg, _, _ in LEAGUES) if d]
    wjson(os.path.join(OUT, "ligas.json"), {"updatedAt": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
                                            "source": "API-Football", "ligas": ligas})
    print(f"Consultas usadas: {_quota['used']}. Quedan hoy: {_quota['left']}.")
    if not ok:
        sys.exit("Ninguna liga se pudo actualizar.")


if __name__ == "__main__":
    main()
