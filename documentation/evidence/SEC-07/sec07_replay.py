"""SEC-07 replay for the live demo (synthetic data, throw-away keys). Produced app_replay.txt.

Signs a distribution acknowledgment with an officer key from a throw-away test
CA, verifies it, then modifies it in several ways. Writes officer.crt,
officer_pub.pem, ack.json, ack_modified.json and ack.sig to OUT_DIR so the same
check can be repeated with openssl (commands printed at the end).

Run from backend/ (Git Bash):
  mkdir -p /tmp/sec07
  PYTHONPATH=$PWD JWT_SECRET=<32+ chars test value> FIELD_ENCRYPTION_KEY=$(openssl rand -base64 32) \
  BACKUP_KEY=x DATABASE_URL=sqlite:// OUT_DIR=/tmp/sec07 python ../documentation/evidence/SEC-07/sec07_replay.py
"""
import base64, os
from pathlib import Path
from cryptography.hazmat.primitives import serialization
from app.services.signing import canonical_json, sign, verify
from app.tests.pki_helpers import key_pem, make_ca, pem, rsa_key

out = Path(os.environ.get("OUT_DIR", "."))
ca = make_ca()
cert, key = ca.issue("sec07-officer-a", key=rsa_key(3072))
other_cert, other_key = ca.issue("sec07-officer-b", key=rsa_key(3072))
ack = {"type": "aidflow.distribution_acknowledgment", "version": 1, "distribution_id": 41,
       "beneficiary_id": 7, "officer_id": 3, "completed_at": "2026-12-09T10:30:00+00:00",
       "items": [{"item_id": 2, "quantity": 5}, {"item_id": 9, "quantity": 1}]}
payload = canonical_json(ack)
sig = sign(key_pem(key), payload)
print(f"# signed payload ({len(payload)} bytes)\n{payload.decode()}\n# signature (RSA-PSS SHA-256, {len(sig)} bytes, base64)\n{base64.b64encode(sig).decode()}\n")

def case(label, p, s, c=pem(cert)):
    print(f"{'VALID  ' if verify(c, p, s) else 'INVALID'}  {label}")

case("1. original acknowledgment, officer A's certificate", payload, sig)
mod = dict(ack, items=[{"item_id": 2, "quantity": 50}, {"item_id": 9, "quantity": 1}])
case("2. quantity 5 changed to 50", canonical_json(mod), sig)
case("3. beneficiary 7 changed to 8", canonical_json(dict(ack, beneficiary_id=8)), sig)
case("4. one line removed", canonical_json(dict(ack, items=ack["items"][:1])), sig)
case("5. one trailing space added to the payload", payload + b" ", sig)
bad = bytearray(sig); bad[100] ^= 0x01
case("6. one bit of the signature flipped", payload, bytes(bad))
case("7. same payload, signature by officer B, checked with A's certificate", payload, sign(key_pem(other_key), payload))
case("8. key order changed (canonical JSON gives the same bytes)", canonical_json(dict(reversed(list(ack.items())))), sig)

(out / "officer.crt").write_bytes(pem(cert))
(out / "officer_pub.pem").write_bytes(cert.public_key().public_bytes(
    serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
(out / "ack.json").write_bytes(payload)
(out / "ack_modified.json").write_bytes(canonical_json(mod))
(out / "ack.sig").write_bytes(sig)
print(f"""
# independent check with openssl (files in {out}):
openssl dgst -sha256 -sigopt rsa_padding_mode:pss -sigopt rsa_pss_saltlen:32 -verify officer_pub.pem -signature ack.sig ack.json
openssl dgst -sha256 -sigopt rsa_padding_mode:pss -sigopt rsa_pss_saltlen:32 -verify officer_pub.pem -signature ack.sig ack_modified.json""")
