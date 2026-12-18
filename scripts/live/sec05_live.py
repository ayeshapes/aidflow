print("# SEC-05 live: a tampered ciphertext is refused, logged, and restored")
import base64
a_id, A = make_user("field", "sec05-f")
person = {"full_name": f"Synthetic Sec Five {TS}", "national_id": "00000-0000000-5", "phone": "+92 300 0000005",
          "address": "House 5, Synthetic Street", "household_size": 4, "region": "Test Region SEC05"}
r = c.post("/api/beneficiaries", headers=A, json=person); show("register", r); bid = r.json()["id"]
with engine.connect() as conn:
    tok = conn.execute(text("SELECT phone_enc FROM beneficiaries WHERE id=:i"), {"i": bid}).scalar_one()
print(f"# saved original phone_enc: {tok[:30]}...\n")
try:
    blob = bytearray(base64.b64decode(tok[3:])); blob[12] ^= 0x01
    bad = "v1:" + base64.b64encode(bytes(blob)).decode()
    with engine.begin() as conn: conn.execute(text("UPDATE beneficiaries SET phone_enc=:v WHERE id=:i"), {"v": bad, "i": bid})
    print("# tampered: flipped one bit of the first ciphertext byte with raw SQL\n")
    r1 = c.get(f"/api/beneficiaries/{bid}", headers=A); show("read after tampering", r1)
    check("tampered record is refused", "HTTP 500/422 with DECRYPTION_FAILED, no plaintext", f"HTTP {r1.status_code}", r1.status_code >= 400 and "Synthetic" not in r1.text and "0000005" not in r1.text)
    with S() as db:
        row = db.scalars(select(AuditLog).where(AuditLog.target == f"beneficiary:{bid}").order_by(AuditLog.id.desc())).first()
        print(f"# newest audit row for the record: action={row.action} outcome={row.outcome} details={row.details}\n")
        check("failure audited", "beneficiary_view outcome=failure DECRYPTION_FAILED", f"{row.action} {row.outcome} {row.details}", row.outcome == "failure" and "DECRYPTION_FAILED" in str(row.details))
        v = audit.verify_chain(db); print(f"# audit chain: {v}\n")
finally:
    with engine.begin() as conn: conn.execute(text("UPDATE beneficiaries SET phone_enc=:v WHERE id=:i"), {"v": tok, "i": bid})
    print("# original token put back")
with engine.connect() as conn: now = conn.execute(text("SELECT phone_enc FROM beneficiaries WHERE id=:i"), {"i": bid}).scalar_one()
check("stored token equals the saved one", "identical", "identical" if now == tok else "DIFFERENT", now == tok)
r2 = c.get(f"/api/beneficiaries/{bid}", headers=A); show("read after restoring", r2)
check("record reads normally again", "HTTP 200, phone returned", r2.status_code, r2.status_code == 200 and r2.json().get("phone") == person["phone"])
retire(a_id); finish("SEC-05")
