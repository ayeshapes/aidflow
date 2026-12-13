"""P2-06 corrections: a new signed version, only the stock difference, the original untouched."""
from sqlalchemy import select

from app.models import Acknowledgment, DistributionItem, InventoryItem
from app.tests.test_sec07_api import (  # noqa: F401  (fixtures)
    F, PASSWORD, Session_, audit_spy, client, code, engine, n_movements, pki_env, sign,
    signed_distribution, users, verify,
)


def setup(client, Session_, users, pki_env):
    """A signed distribution: 3 units of `item_id` and 2 units of a second item (kept in KEEP)."""
    dist_id, item_id, ack_id, _ = signed_distribution(client, Session_, users, pki_env)
    with Session_() as db:
        KEEP[dist_id] = [{"item_id": line.item_id, "quantity": line.quantity} for line in db.scalars(
            select(DistributionItem).where(DistributionItem.distribution_id == dist_id,
                                           DistributionItem.item_id != item_id))]
    return dist_id, ack_id, item_id


KEEP = {}


def lines(dist_id, item_id, quantity):
    """The complete corrected list: only `item_id` changes."""
    return [{"item_id": item_id, "quantity": quantity}, *KEEP[dist_id]]


def correct(client, users, dist_id, items, password=PASSWORD, reason="Counted wrong"):
    return client.post(f"/api/distributions/{dist_id}/corrections", headers=users[F]["headers"],
                       json={"items": items, "correction_reason": reason, "password": password})


def state(Session_, dist_id, item_id):
    with Session_() as db:
        qty = db.scalar(select(DistributionItem.quantity).where(DistributionItem.distribution_id == dist_id,
                                                                DistributionItem.item_id == item_id))
        return qty, db.get(InventoryItem, item_id).quantity_on_hand, n_movements(Session_)


def test_correction_adds_a_version_and_moves_only_the_difference(client, Session_, users, pki_env):
    dist_id, ack_id, item_id = setup(client, Session_, users, pki_env)
    _, on_hand, moves = state(Session_, dist_id, item_id)
    with Session_() as db:
        original = db.get(Acknowledgment, ack_id).payload

    r = correct(client, users, dist_id, lines(dist_id, item_id, 1))
    assert r.status_code == 201, r.text
    assert r.json()["version"] == 2 and r.json()["supersedes_id"] == ack_id
    assert state(Session_, dist_id, item_id) == (1, on_hand + 2, moves + 1)
    with Session_() as db:
        assert db.get(Acknowledgment, ack_id).payload == original
    for ack in (ack_id, r.json()["id"]):
        v = verify(client, users, ack).json()
        assert v["signature_valid"] and v["payload_hash_match"] and v["previous_version_linked"], v


def test_over_large_correction_changes_nothing(client, Session_, users, pki_env):
    dist_id, _, item_id = setup(client, Session_, users, pki_env)
    before = state(Session_, dist_id, item_id)
    r = correct(client, users, dist_id, lines(dist_id, item_id, 1_000_000))
    assert r.status_code == 409 and code(r) == "STOCK_TOO_LOW", r.text
    assert state(Session_, dist_id, item_id) == before
    with Session_() as db:
        assert len(db.scalars(select(Acknowledgment)).all()) == 1


def test_wrong_password_and_no_change_are_refused(client, Session_, users, pki_env):
    dist_id, _, item_id = setup(client, Session_, users, pki_env)
    before = state(Session_, dist_id, item_id)
    r = correct(client, users, dist_id, lines(dist_id, item_id, 1), password="not-the-password-1")
    assert r.status_code == 403 and code(r) == "INVALID_CREDENTIALS"
    r = correct(client, users, dist_id, lines(dist_id, item_id, before[0]))
    assert r.status_code == 409 and code(r) == "INVALID_STATE"
    assert state(Session_, dist_id, item_id) == before


def test_a_tampered_record_cannot_be_corrected(client, Session_, users, pki_env):
    dist_id, _, item_id = setup(client, Session_, users, pki_env)
    with Session_() as db:
        db.scalar(select(DistributionItem).where(DistributionItem.distribution_id == dist_id,
                                                 DistributionItem.item_id == item_id)).quantity += 5
        db.commit()
    before = state(Session_, dist_id, item_id)
    r = correct(client, users, dist_id, lines(dist_id, item_id, 1))
    assert r.status_code == 409 and code(r) == "INTEGRITY_FAILED", r.text
    assert state(Session_, dist_id, item_id) == before


def test_an_item_left_out_goes_back_to_stock(client, Session_, users, pki_env):
    dist_id, _, item_id = setup(client, Session_, users, pki_env)
    other = KEEP[dist_id][0]
    with Session_() as db:
        on_hand = db.get(InventoryItem, other["item_id"]).quantity_on_hand
    r = correct(client, users, dist_id, [{"item_id": item_id, "quantity": 3}])
    assert r.status_code == 201, r.text
    with Session_() as db:
        assert db.get(InventoryItem, other["item_id"]).quantity_on_hand == on_hand + other["quantity"]
