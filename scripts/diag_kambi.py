import json, os, sys
sys.path.insert(0, os.path.dirname(__file__))
sys.argv = [sys.argv[0], "data"]
import cuotas_rushbet as k
APP = "1 X 2 1X X2 btts nobtts hs as o15 o25 u25 o35 u35 hm15 hm25 hp15 am15 am25 ap15 c7.5 c8.5 c9.5 c10.5 c11.5 cu115 cmh cma k2.5 k3.5 k4.5 k5.5 ku55 kboth".split()
WANT = ("full time", "double chance", "both teams to score", "total goals", "total goals by", "handicap", "asian handicap",
        "total corners", "most corners", "total cards", "player's shots on target (settled using opta data)")
paths = k.league_paths()
for lg in ["eng.1", "esp.1", "ger.1", "fra.1", "col.1", "uefa.europa.conf"]:
    evs = k.league_events(paths[lg])
    for n, ev in enumerate(evs[:3]):
        j = k.get(f"betoffer/event/{ev['id']}.json")
        bos = j.get("betOffers") or []
        rb = k.parse_offers(bos, ev.get("homeName", ""), ev.get("awayName", ""))
        print("==", lg, ev.get("name"), ev.get("state"), "faltan:", [x for x in APP if x not in rb])
        if n: continue
        for bo in bos:
            c = ((bo.get("criterion") or {}).get("englishLabel") or "").lower()
            if not any(c == w or (w.endswith("by") and c.startswith(w)) for w in WANT): continue
            outs = [(o.get("type"), o.get("englishLabel") or o.get("label"), o.get("participant"), o.get("participantId"), o.get("line"), o.get("odds"), o.get("status")) for o in bo.get("outcomes") or []]
            print("  #", c, "|", (bo.get("betOfferType") or {}).get("englishName"), "| susp", bo.get("suspended"), "| tags", bo.get("tags"))
            for o in outs[:4]: print("      ", o)
        pl = [bo for bo in bos if "player's shots on target" in ((bo.get("criterion") or {}).get("englishLabel") or "").lower()]
        if pl:
            print("  PLAYER keys:", sorted(pl[0].keys()), "outcome keys:", sorted(pl[0]["outcomes"][0].keys()))
            print("  ", json.dumps(pl[0])[:1500])
