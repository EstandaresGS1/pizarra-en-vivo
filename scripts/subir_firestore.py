#!/usr/bin/env python3
"""Sube data/<liga>.json a Firestore (colección "ligas") para la app privada.
Necesita FIREBASE_SERVICE_ACCOUNT (JSON de la cuenta de servicio). Con ADMIN_EMAIL, deja esa cuenta como administradora.
Solo escribe las competiciones que cambiaron: el plan gratis de Firestore tiene un cupo diario de lecturas y escrituras.
La hora de la última lectura y las huellas de lo ya subido van en el documento "_estado"."""
import hashlib, json, os, sys
import firebase_admin
from firebase_admin import credentials, firestore, auth

from competiciones import CODIGOS

DATA = sys.argv[1] if len(sys.argv) > 1 else "data"

firebase_admin.initialize_app(credentials.Certificate(json.loads(os.environ["FIREBASE_SERVICE_ACCOUNT"])))
db = firestore.client()
col = db.collection("ligas")


def huella(d):
    """Resumen del contenido sin las horas de lectura, que cambian en cada corrida aunque nada más cambie."""
    d = {k: v for k, v in d.items() if k not in ("updatedAt", "date", "days", "rbAt", "rbPreAt")}
    d["matches"] = [{k: v for k, v in m.items() if k not in ("rbAt", "rbPreAt")} for m in d.get("matches") or []]
    return hashlib.sha1(json.dumps(d, sort_keys=True).encode()).hexdigest()


prev = (col.document("_estado").get().to_dict() or {}).get("huellas") or {}
huellas, cambios, ultimo = dict(prev), [], {}
for lg in CODIGOS:
    p = os.path.join(DATA, lg + ".json")
    if not os.path.exists(p):
        continue
    with open(p) as fh:
        txt = fh.read()
    d = json.loads(txt)
    if (d.get("updatedAt") or "") > (ultimo.get("updatedAt") or ""):
        ultimo = {"lg": "_estado", "updatedAt": d["updatedAt"], "date": d.get("date")}
    h = huella(d)
    if prev.get(lg) != h:
        huellas[lg] = h
        # Firestore no acepta listas dentro de listas: el documento va como texto.
        cambios.append((lg, {"lg": lg, "updatedAt": d.get("updatedAt"), "data": txt}))
for i in range(0, len(cambios), 20):  # en tandas: cada envío admite 10 MB
    batch = db.batch()
    for lg, doc in cambios[i:i + 20]:
        batch.set(col.document(lg), doc)
    batch.commit()
if ultimo:  # al final: si algo falla antes, la próxima corrida vuelve a subirlo
    col.document("_estado").set({**ultimo, "huellas": huellas, "data": json.dumps(ultimo)})
print(f"Firestore: {len(cambios)} competiciones subidas de {len(huellas)}.")

admin = os.environ.get("ADMIN_EMAIL", "").strip()
if admin:
    try:
        u = auth.get_user_by_email(admin)
        db.collection("admins").document(u.uid).set({"email": admin})
        db.collection("usuarios").document(u.uid).set({"email": admin, "aprobado": True}, merge=True)
        print("Administrador listo.")
    except auth.UserNotFoundError:
        print("El administrador todavía no ha creado su cuenta en la app.")
