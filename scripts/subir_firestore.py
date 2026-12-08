#!/usr/bin/env python3
"""Sube data/<liga>.json a Firestore (colección "ligas") para la app privada.
Necesita FIREBASE_SERVICE_ACCOUNT (JSON de la cuenta de servicio). Con ADMIN_EMAIL, deja esa cuenta como administradora."""
import json, os, sys
import firebase_admin
from firebase_admin import credentials, firestore, auth

DATA = sys.argv[1] if len(sys.argv) > 1 else "data"
LIGAS = ["eng.1", "esp.1", "ita.1", "ger.1", "fra.1", "ned.1", "por.1", "bel.1", "tur.1", "sco.1",
         "uefa.champions", "uefa.europa", "uefa.europa.conf", "col.1"]

firebase_admin.initialize_app(credentials.Certificate(json.loads(os.environ["FIREBASE_SERVICE_ACCOUNT"])))
db = firestore.client()
batch, n = db.batch(), 0
for lg in LIGAS:
    p = os.path.join(DATA, lg + ".json")
    if not os.path.exists(p):
        continue
    with open(p) as fh:
        txt = fh.read()
    d = json.loads(txt)
    # Firestore no acepta listas dentro de listas: el documento va como texto.
    batch.set(db.collection("ligas").document(lg), {"lg": lg, "updatedAt": d.get("updatedAt"), "data": txt})
    n += 1
batch.commit()
print(f"Firestore: {n} ligas subidas.")

admin = os.environ.get("ADMIN_EMAIL", "").strip()
if admin:
    try:
        u = auth.get_user_by_email(admin)
        db.collection("admins").document(u.uid).set({"email": admin})
        db.collection("usuarios").document(u.uid).set({"email": admin, "aprobado": True}, merge=True)
        print("Administrador listo.")
    except auth.UserNotFoundError:
        print("El administrador todavía no ha creado su cuenta en la app.")
