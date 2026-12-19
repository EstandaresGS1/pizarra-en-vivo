#!/usr/bin/env python3
"""Agrega a cada partido de data/<liga>.json las cuotas de Rushbet (Colombia).

Rushbet usa la plataforma Kambi, que publica su oferta de apuestas como JSON en
"offering-api". Para cada liga se pide la lista de partidos y, por cada partido que
coincida con uno de la app (mismo par de equipos y hora parecida), todas sus apuestas.
Las cuotas quedan en el partido como  "rb": {"1": 2.10, "X": 3.40, "o25": 1.85, ...}
con las mismas claves de mercado que usa la app, y la hora de lectura en "rbAt".
Los remates al arco por jugador quedan en "rbp": {id_jugador_ESPN: {"1": cuota ≥1 al arco, "2": cuota ≥2}}.

Rushbet quita o suspende apuestas cuando el partido empieza y las borra al terminar. Para que no
desaparezcan, cada lectura se guarda en un archivo de memoria (RUSHBET_CACHE, por defecto
data/cuotas/rushbet.json) y la última cuota antes del inicio queda en "rbPre": la app la usa
cuando en juego falta una cuota y en los partidos terminados.

Uso: python3 scripts/cuotas_rushbet.py data
Si Kambi no responde (bloqueo de red o de país), no se toca nada y el script sale bien:
la app sigue funcionando sin cuotas, y en la combinada se pueden escribir a mano.
"""
import concurrent.futures as cf
import datetime
import difflib
import json
import os
import re
import sys
import unicodedata
import urllib.error
import urllib.request

DATA = sys.argv[1] if len(sys.argv) > 1 else "data"
OFFERING = os.environ.get("RUSHBET_OFFERING", "rsico")  # código de Rushbet Colombia en Kambi
HOSTS = [h for h in os.environ.get("RUSHBET_HOSTS", "").split(",") if h] or [
    "https://us1.offering-api.kambicdn.com", "https://eu-offering-api.kambicdn.com"]
# (8/12/2026: desde GitHub Actions solo us1 responde para rsico; los servidores eu dan 429 "No access")
PARAMS = "lang=en_GB&market=CO&client_id=2&channel_id=1&ncid=1&useCombined=true"
# liga de la app -> (país en Kambi, nombres posibles de la liga). La ruta exacta se busca en group.json.
KAMBI = {"eng.1": ("england", ["premier league"]), "esp.1": ("spain", ["la liga"]), "ita.1": ("italy", ["serie a"]),
         "ger.1": ("germany", ["bundesliga"]), "fra.1": ("france", ["ligue 1"]), "ned.1": ("netherlands", ["eredivisie"]),
         "por.1": ("portugal", ["liga portugal", "primeira liga", "liga portugal betclic"]),
         "bel.1": ("belgium", ["pro league", "jupiler pro league", "first division a", "jupiler league"]),
         "tur.1": ("turkey", ["super lig", "süper lig", "superliga"]), "sco.1": ("scotland", ["premiership", "scottish premiership"]),
         # las copas de la UEFA cuelgan directo de Football (sin país): ruta = <termKey>/all, p. ej. champions_league/all
         "uefa.champions": (None, ["champions league", "uefa champions league"]),
         "uefa.europa": (None, ["europa league", "uefa europa league"]),
         "uefa.europa.conf": (None, ["conference league", "uefa conference league", "europa conference league"]),
         "col.1": ("colombia", ["liga dimayor", "primera a", "liga betplay", "liga betplay dimayor", "primera a, clausura", "primera a, apertura"])}
LIGAS = list(KAMBI)
HOST = None  # el primero que responda
CACHE = os.environ.get("RUSHBET_CACHE") or os.path.join(DATA, "cuotas", "rushbet.json")
GUARDAR_DIAS = 3  # días que se guardan las cuotas de un partido después de jugado


def get(path):
    """Pide una ruta de offering-api probando los servidores conocidos."""
    global HOST
    err = None
    for h in ([HOST] if HOST else HOSTS):
        url = f"{h}/offering/v2018/{OFFERING}/{path}{'&' if '?' in path else '?'}{PARAMS}"
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=20) as r:
                j = json.loads(r.read().decode("utf-8"))
            HOST = h
            return j
        except urllib.error.HTTPError as e:
            if e.code == 404:  # el servidor responde, pero la liga o el partido no está en la oferta ahora
                HOST = h
                raise
            err = e
        except Exception as e:  # noqa
            err = e
    raise err


STOP = {"fc", "cf", "ac", "sc", "afc", "ssc", "as", "ud", "cd", "rc", "rcd", "club", "de", "the", "sv", "vfb", "vfl",
        "tsg", "fk", "sk", "bk", "if", "us", "ogc", "losc", "stade", "real", "1", "04", "05", "1899", "1846", "calcio",
        "and", "hotspur", "albion", "wanderers", "united", "city", "town"}
ALIAS = {"man": "manchester", "utd": "united", "wolves": "wolverhampton", "spurs": "tottenham", "inter": "internazionale",
         "psg": "paris", "gladbach": "monchengladbach", "leverkusen": "bayer", "atletico": "atletico", "atl": "atletico",
         "sociedad": "sociedad", "nottm": "nottingham", "forest": "nottingham", "saint": "st", "munchen": "munich"}


def toks(name):
    s = unicodedata.normalize("NFD", name or "").encode("ascii", "ignore").decode().lower()
    s = re.sub(r"[^a-z0-9 ]", " ", s)
    out = [ALIAS.get(t, t) for t in s.split()]
    keep = [t for t in out if t not in STOP]
    return keep or out


def sim(a, b):
    """Parecido entre dos nombres de equipo (0 a 1)."""
    ta, tb = toks(a), toks(b)
    if not ta or not tb:
        return 0.0
    sa, sb = set(ta), set(tb)
    inter = len(sa & sb) / min(len(sa), len(sb))
    pref = any(x.startswith(y) or y.startswith(x) for x in sa for y in sb if min(len(x), len(y)) >= 4)
    ratio = difflib.SequenceMatcher(None, " ".join(ta), " ".join(tb)).ratio()
    return max(inter, ratio, 0.8 if pref else 0)


def team_sim(team, kname):
    return max(sim(team.get("full") or "", kname), sim(team.get("name") or "", kname))


def ts(iso):
    return datetime.datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp()


def match_events(matches, events):
    """Empareja partidos de la app con eventos de Kambi. Devuelve {id_partido: evento}."""
    pairs = []
    for m in matches:
        for ev in events:
            try:
                dt = abs(ts(m["date"]) - ts(ev["start"]))
            except Exception:  # noqa
                continue
            if dt > 3 * 3600:
                continue
            sh, sa = team_sim(m["home"], ev.get("homeName", "")), team_sim(m["away"], ev.get("awayName", ""))
            if min(sh, sa) < 0.5 or sh + sa < 1.25:
                continue
            pairs.append((sh + sa - dt / 86400, m["id"], ev["id"], ev))
    out, used = {}, set()
    for _, mid, eid, ev in sorted(pairs, key=lambda x: -x[0]):
        if mid in out or eid in used:
            continue
        out[mid] = ev
        used.add(eid)
    return out


def fnum(v):
    return round(v / 1000, 2) if isinstance(v, (int, float)) else None


def line_key(line):
    """2500 -> '25', 11500 -> '115' (como las claves de la app)."""
    return str(line / 1000).replace(".", "")


def parse_offers(offers, home, away):
    """Convierte las apuestas de Kambi a las claves de mercado de la app."""
    rb, players = {}, {}

    def put(k, o):
        if k and k not in rb and fnum(o.get("odds")):
            rb[k] = fnum(o["odds"])

    for bo in offers:
        if bo.get("suspended"):
            continue
        crit = ((bo.get("criterion") or {}).get("englishLabel") or "").strip().lower().replace("’", "'")
        outs = [o for o in bo.get("outcomes") or [] if o.get("status", "OPEN") == "OPEN"]
        if (bo.get("betOfferType") or {}).get("englishName") == "Player Occurrence Line":
            # remates al arco del jugador en todo el partido: línea 0.5 = al menos 1, 1.5 = al menos 2
            if crit.startswith("player's shots on target") and "half" not in crit:
                for o in outs:
                    n = {500: "1", 1500: "2"}.get(o.get("line"))
                    if o.get("type") == "OT_OVER" and n and o.get("participant") and fnum(o.get("odds")):
                        players.setdefault((o["participant"], o.get("eventParticipantId")), {})[n] = fnum(o["odds"])
            continue
        if crit in ("full time", "match odds", "1x2"):
            for o in outs:
                put({"OT_ONE": "1", "OT_CROSS": "X", "OT_TWO": "2"}.get(o.get("type")), o)
        elif crit == "double chance":
            for o in outs:
                put({"1X": "1X", "X2": "X2"}.get((o.get("englishLabel") or o.get("label") or "").upper()), o)
        elif crit == "both teams to score":
            for o in outs:
                put({"OT_YES": "btts", "OT_NO": "nobtts"}.get(o.get("type")), o)
        elif crit == "total goals":
            for o in outs:
                lk = line_key(o.get("line", 0))
                if o.get("type") == "OT_OVER" and lk in ("15", "25", "35"):
                    put("o" + lk, o)
                elif o.get("type") == "OT_UNDER" and lk in ("25", "35"):
                    put("u" + lk, o)
        elif crit.startswith("total goals by "):
            who = crit[len("total goals by "):]
            side = "hs" if sim(who, home) >= sim(who, away) else "as"
            for o in outs:
                if o.get("type") == "OT_OVER" and o.get("line") == 500:
                    put(side, o)
        elif crit in ("handicap", "asian handicap"):
            # "Handicap": OT_ONE/OT_TWO con línea del equipo. "Asian Handicap": OT_UNTYPED con el nombre del equipo.
            for o in outs:
                ln, t = o.get("line"), o.get("type")
                if t == "OT_UNTYPED":
                    lab = o.get("englishLabel") or o.get("label") or ""
                    t = "OT_ONE" if sim(lab, home) >= sim(lab, away) else "OT_TWO"
                if t == "OT_ONE":
                    put({-1500: "hm15", -2500: "hm25", 1500: "hp15"}.get(ln), o)
                elif t == "OT_TWO":
                    put({-1500: "am15", -2500: "am25", 1500: "ap15"}.get(ln), o)
        elif crit in ("total corners", "total corners - full time"):
            for o in outs:
                x = (o.get("line") or 0) / 1000
                if o.get("type") == "OT_OVER" and x in (7.5, 8.5, 9.5, 10.5, 11.5):
                    put("c" + str(x), o)
                elif o.get("type") == "OT_UNDER" and x == 11.5:
                    put("cu115", o)
        elif crit in ("most corners", "corner match bet", "corners 3-way"):
            for o in outs:
                put({"OT_ONE": "cmh", "OT_TWO": "cma"}.get(o.get("type")), o)
        elif crit in ("total cards", "total cards - full time"):
            for o in outs:
                x = (o.get("line") or 0) / 1000
                if o.get("type") == "OT_OVER" and x in (2.5, 3.5, 4.5, 5.5):
                    put("k" + str(x), o)
                elif o.get("type") == "OT_UNDER" and x == 5.5:
                    put("ku55", o)
        elif crit in ("both teams to receive a card", "both teams to be carded"):
            for o in outs:
                put({"OT_YES": "kboth"}.get(o.get("type")), o)
        elif crit in ("total fouls", "total fouls committed"):
            for o in outs:
                x = (o.get("line") or 0) / 1000
                if o.get("type") == "OT_OVER" and x in (19.5, 21.5, 23.5, 25.5):
                    put("f" + str(x), o)
                elif o.get("type") == "OT_UNDER" and x == 25.5:
                    put("fu255", o)
    return rb, players


def home_participant(offers):
    """Id de Kambi del equipo local (sale del 1X2)."""
    for bo in offers:
        if ((bo.get("criterion") or {}).get("englishLabel") or "").strip().lower() in ("full time", "match odds", "1x2"):
            for o in bo.get("outcomes") or []:
                if o.get("type") == "OT_ONE" and o.get("participantId"):
                    return o["participantId"]
    return None


def pname(name):
    s = unicodedata.normalize("NFD", name or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z ]", " ", s).split()


def match_player(name, rows):
    """Busca en la plantilla de ESPN (filas [id, nombre, ...]) al jugador que Kambi llama `name`."""
    a = pname(name)
    if not a:
        return None
    best, score, tie = None, 0.0, False
    for r in rows:
        b = pname(r[1])
        if not b:
            continue
        if a == b:
            return str(r[0])
        sc = difflib.SequenceMatcher(None, " ".join(a), " ".join(b)).ratio()
        if a[-1] == b[-1] and (len(a) == 1 or len(b) == 1 or a[0][0] == b[0][0]):
            sc = max(sc, 0.9)  # mismo apellido e inicial (p. ej. "Vini Jr." vs "Vinicius Junior" no entra; "B. Saka" sí)
        elif set(a) & set(b) and (set(a) <= set(b) or set(b) <= set(a)):
            sc = max(sc, 0.88)  # un nombre contiene al otro: "Rodrygo" / "Rodrygo Goes"
        if sc > score:
            best, score, tie = str(r[0]), sc, False
        elif sc == score and sc >= 0.85:
            tie = True  # dos jugadores igual de parecidos: mejor no adivinar
    return best if score >= 0.85 and not tie else None


def player_odds(players, home_pid, m, rosters):
    """Pasa {(nombre, equipo Kambi): cuotas} a {id_jugador_ESPN: cuotas}."""
    out = {}
    for (name, team_pid), odds in players.items():
        sides = ["home", "away"]
        if home_pid and team_pid:
            sides = ["home"] if team_pid == home_pid else ["away"]
        for side in sides:
            pid = match_player(name, rosters.get(str(m[side]["id"])) or [])
            if pid:
                out[pid] = odds
                break
    return out


def load_cache():
    try:
        with open(CACHE) as fh:
            return json.load(fh)
    except Exception:  # noqa
        return {}


def save_cache(cache):
    limit = datetime.datetime.now(datetime.timezone.utc).timestamp() - GUARDAR_DIAS * 86400
    keep = {k: v for k, v in cache.items() if v.get("date") and ts(v["date"]) >= limit}
    os.makedirs(os.path.dirname(CACHE) or ".", exist_ok=True)
    with open(CACHE, "w") as fh:
        json.dump(keep, fh, ensure_ascii=False, separators=(",", ":"))


def apply_odds(m, fresh, fresh_p, now, cache):
    """Junta lo leído ahora con lo guardado y deja en el partido rb, rbPre, rbp y rbAt."""
    c = cache.setdefault(str(m["id"]), {})
    c["date"] = m.get("date")
    if fresh:
        c["rb"], c["rbAt"] = fresh, now
        if m.get("state") == "pre":
            # antes del inicio: lo nuevo manda, y lo que Rushbet quitó un rato se conserva
            c["pre"] = {**(c.get("pre") or {}), **fresh}
            c["preAt"] = now
    if fresh_p and m.get("state") == "pre":
        c["rbp"] = {**(c.get("rbp") or {}), **fresh_p}
    for k in ("rb", "rbAt", "rbPre", "rbPreAt", "rbp"):
        m.pop(k, None)
    if m.get("state") == "pre":
        if c.get("pre"):
            m["rb"], m["rbAt"] = c["pre"], c.get("preAt")
    else:
        if fresh and m.get("state") == "in":
            m["rb"], m["rbAt"] = fresh, now
        if c.get("pre"):
            m["rbPre"], m["rbPreAt"] = c["pre"], c.get("preAt")
    if fresh_p and m.get("state") != "post":
        m["rbp"] = {**(c.get("rbp") or {}), **fresh_p}
    elif c.get("rbp"):
        m["rbp"] = c["rbp"]
    return bool(m.get("rb") or m.get("rbPre"))


def league_paths():
    """Busca en group.json la ruta de Kambi de cada liga (p. ej. spain/la_liga)."""
    g = get("group.json")["group"]
    fb = next((x for x in g.get("groups") or [] if x.get("englishName") == "Football"), {})
    countries = {c.get("termKey"): c for c in fb.get("groups") or []}
    out = {}
    for lg, (country, names) in KAMBI.items():
        c = countries.get(country) if country else fb
        if not c:
            continue
        subs = [(s_.get("englishName") or "").lower() for s_ in c.get("groups") or []]
        ok = [i for i, nm in enumerate(subs) if nm in names]
        ok = ok or [i for i, nm in enumerate(subs) if any(n in nm for n in names) and not any(x in nm for x in ("women", "(w)", "u2", "u1", "cup", "2", "championship"))]
        if ok:
            key = (c.get('groups') or [])[ok[0]]['termKey']
            out[lg] = f"{country}/{key}" if country else f"{key}/all"  # listView pide región/liga: la copa va con "all"
    return out


def league_events(path):
    j = get(f"listView/football/{path}/all/matches.json")
    return [e["event"] for e in j.get("events") or [] if (e.get("event") or {}).get("homeName")]


def read_league(lg, doc, path):
    """Lee de Kambi las cuotas de los partidos de una liga. Devuelve {id_partido: (rb, jugadores, local)}."""
    matches = [m for m in doc.get("matches") or [] if m.get("state") != "post"]
    if not matches:
        return {}
    events = league_events(path)
    pairs = match_events(matches, events)

    def offers(item):
        mid, ev = item
        try:
            j = get(f"betoffer/event/{ev['id']}.json")
            bos = j.get("betOffers") or []
            rb, pl = parse_offers(bos, ev.get("homeName", ""), ev.get("awayName", ""))
            return mid, (rb, pl, home_participant(bos))
        except Exception as e:  # noqa
            print(f"Rushbet {lg} {ev.get('name')}: sin apuestas ({e})")
            return mid, None
    with cf.ThreadPoolExecutor(6) as ex:
        got = {k: v for k, v in ex.map(offers, pairs.items()) if v}
    print(f"Rushbet {lg}: {len(matches)} por jugar o en juego, {len(events)} en Rushbet, {len(pairs)} emparejados, {len(got)} leídos")
    return got


def main():
    now = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    docs = {}
    for lg in LIGAS:
        p = os.path.join(DATA, lg + ".json")
        if os.path.exists(p):
            with open(p) as fh:
                docs[lg] = json.load(fh)
    if not docs:
        print("Rushbet: no hay datos de ligas para completar.")
        return
    cache = load_cache()
    print(f"Rushbet: {len(cache)} partidos en la memoria de cuotas.")
    try:
        paths = league_paths()
        print("Rushbet: ligas encontradas " + ", ".join(f"{k}={v}" for k, v in paths.items()))
    except Exception as e:  # noqa
        print(f"::warning::Rushbet: no se pudo leer la oferta ({e}); se usan las cuotas guardadas.")
        paths = None
    total = jug = 0
    for lg, doc in docs.items():
        got = {}
        if paths is not None:
            if lg not in paths:
                if any(m.get("state") != "post" for m in doc.get("matches") or []):
                    print(f"::warning::Rushbet {lg}: la liga no aparece en la oferta")
            else:
                try:
                    got = read_league(lg, doc, paths[lg])
                except Exception as e:  # noqa
                    print(f"::warning::Rushbet {lg}: no se pudo leer la lista de partidos ({e})")
        rosters = doc.get("rosters") or {}
        n = 0
        for m in doc.get("matches") or []:
            rb, pl, home_pid = got.get(m["id"]) or (None, None, None)
            rbp = player_odds(pl, home_pid, m, rosters) if pl else None
            if pl:
                print(f"  {m['home']['name']} - {m['away']['name']}: remates de {len(rbp)} de {len(pl)} jugadores emparejados")
            if apply_odds(m, rb, rbp, now, cache):
                n += 1
            jug += len(m.get("rbp") or {})
        if paths is not None:
            doc["rbAt"] = now
        total += n
        with open(os.path.join(DATA, lg + ".json"), "w") as fh:
            json.dump(doc, fh, ensure_ascii=False, separators=(",", ":"))
    save_cache(cache)
    lp = os.path.join(DATA, "ligas.json")
    if os.path.exists(lp):
        with open(lp) as fh:
            all_ = json.load(fh)
        all_["ligas"] = [docs.get(d.get("lg"), d) for d in all_.get("ligas") or []]
        with open(lp, "w") as fh:
            json.dump(all_, fh, ensure_ascii=False, separators=(",", ":"))
    print(f"Rushbet: {total} partidos con cuotas y {jug} jugadores con cuota de remates (servidor {HOST}).")


if __name__ == "__main__":
    main()
