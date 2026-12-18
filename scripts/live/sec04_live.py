print("# SEC-04 live: PII encrypted at rest; a field officer sees only their own beneficiaries")
a_id, A = make_user("field", "sec04-fa"); b_id, B = make_user("field", "sec04-fb")
person = {"full_name": f"Synthetic Person {TS}", "national_id": "00000-0000000-4", "phone": "+92 300 0000004",
          "address": "House 4, Synthetic Street", "household_size": 3, "region": "Test Region SEC04"}
r = c.post("/api/beneficiaries", headers=A, json=person); show("A registers a beneficiary", r)
bid = r.json()["id"]
with engine.connect() as conn:
    row = conn.execute(text("SELECT full_name_enc, national_id_enc, phone_enc, address_enc FROM beneficiaries WHERE id=:i"), {"i": bid}).one()
print("# raw stored values (what a database admin sees):")
for n, v in zip(("full_name_enc", "national_id_enc", "phone_enc", "address_enc"), row): print(f"{n}: {v[:40]}...")
print()
check("every PII column starts with v1: (ciphertext)", "4 of 4 start with v1:", f"{sum(v.startswith('v1:') for v in row)} of 4", all(v.startswith("v1:") for v in row))
check("no plaintext in the stored row", "no 'Synthetic' / digits of phone", "found" if any("Synthetic" in v or "0000004" in v for v in row) else "none", not any("Synthetic" in v or "0000004" in v for v in row))
rA = c.get(f"/api/beneficiaries/{bid}", headers=A); show("A reads own record", rA)
check("officer A reads own record", "HTTP 200 with decrypted name", rA.status_code, rA.status_code == 200 and rA.json().get("full_name") == person["full_name"])
rB = c.get(f"/api/beneficiaries/{bid}", headers=B); show("B reads A's record", rB)
check("officer B is refused A's record", "HTTP 404", rB.status_code, rB.status_code == 404)
lB = c.get("/api/beneficiaries", headers=B); ids = [x["id"] for x in lB.json().get("items", lB.json())] if lB.status_code == 200 else []
check("officer B's list does not contain A's record", f"{bid} not in list", f"list={ids}", bid not in ids)
with S() as db:
    rows = db.scalars(select(AuditLog).order_by(AuditLog.id.desc()).limit(10)).all()
blob = json.dumps([str(x.details) for x in rows])
check("no PII in the newest 10 audit entries", "no name/phone in details", "found" if ("Synthetic Person" in blob or "0000004" in blob) else "none", "Synthetic Person" not in blob and "0000004" not in blob)
retire(a_id, b_id); finish("SEC-04")
