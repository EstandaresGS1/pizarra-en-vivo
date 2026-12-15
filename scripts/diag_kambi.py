import json, os, sys, collections
sys.path.insert(0, os.path.dirname(__file__))
sys.argv = [sys.argv[0], "data"]
import cuotas_rushbet as k
os.makedirs("diag", exist_ok=True)
paths = k.league_paths()
for lg in ["eng.1", "esp.1", "ita.1", "uefa.europa.conf", "col.1"]:
    try:
        evs = k.league_events(paths[lg])
    except Exception as e:
        print(lg, "ERR", e); continue
    for ev in evs[:2]:
        for q in ["", "?includeParticipants=true"]:
            try:
                j = k.get(f"betoffer/event/{ev['id']}.json{q}")
            except Exception as e:
                print(lg, ev.get("name"), q, "ERR", e); continue
            json.dump(j, open(f"diag/{lg}_{ev['id']}{'_p' if q else ''}.json", "w"))
            c = collections.Counter()
            for bo in j.get("betOffers") or []:
                c[((bo.get("criterion") or {}).get("englishLabel"), (bo.get("betOfferType") or {}).get("englishName"), bo.get("suspended"))] += 1
            print("==", lg, ev.get("name"), ev.get("state"), q, len(j.get("betOffers") or []))
            for kk, v in sorted(c.items(), key=str): print("   ", kk, v)
