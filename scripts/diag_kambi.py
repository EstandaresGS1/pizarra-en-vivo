import base64, gzip, json, os, subprocess, sys
run = lambda *a: subprocess.run([sys.executable, *a], check=True)
run("scripts/actualizar_espn.py", "data")
run("scripts/cuotas_rushbet.py", "data")
print("---- segunda pasada (usa la memoria) ----")
run("scripts/cuotas_rushbet.py", "data")
tot = falt = 0
for lg in ["eng.1", "esp.1", "ita.1", "ger.1", "fra.1", "uefa.europa.conf", "col.1"]:
    d = json.load(open(f"data/{lg}.json"))
    for m in d["matches"]:
        ros = {str(r[0]): r[1] for t in (m["home"]["id"], m["away"]["id"]) for r in (d.get("rosters") or {}).get(t) or []}
        print(lg, m["state"], m["home"]["name"], "-", m["away"]["name"], "| rb", len(m.get("rb") or {}), "| pre", len(m.get("rbPre") or {}), "| jugadores", len(m.get("rbp") or {}))
for lg in ["eng.1", "esp.1"]:
    print("DUMP", lg, base64.b64encode(gzip.compress(open(f"data/{lg}.json", "rb").read())).decode())
