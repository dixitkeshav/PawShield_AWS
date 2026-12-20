"""Local SQLite inventory adapter. Each mutation uses a separate connection."""
from contextlib import closing
import sqlite3
import time


class Conflict(Exception):
    pass


SCHEMA = """
CREATE TABLE IF NOT EXISTS resources(
    id TEXT PRIMARY KEY, available INTEGER NOT NULL CHECK(available >= 0),
    reserved INTEGER NOT NULL DEFAULT 0 CHECK(reserved >= 0)
);
CREATE TABLE IF NOT EXISTS offers(
    id TEXT PRIMARY KEY, resource_id TEXT NOT NULL REFERENCES resources(id),
    volunteer_id TEXT NOT NULL, quantity INTEGER NOT NULL CHECK(quantity > 0),
    expires_at INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'offered'
);
CREATE TABLE IF NOT EXISTS audit(
    offer_id TEXT NOT NULL REFERENCES offers(id), action TEXT NOT NULL,
    actor_id TEXT NOT NULL, occurred_at INTEGER NOT NULL,
    PRIMARY KEY(offer_id, action)
);
"""


def connect(path):
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def initialize(path):
    with closing(connect(path)) as conn:
        conn.executescript(SCHEMA)


def transition(path, offer_id, actor_id, action, *, coordinator=False, notes=None):
    allowed = {
        "accept": ("offered", "accepted"),
        "decline": ("offered", "declined"),
        "submit": ("accepted", "pending_verification"),
        "verify": ("pending_verification", "completed"),
    }
    with closing(connect(path)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        offer = conn.execute(
            "SELECT resource_id, volunteer_id, quantity, expires_at, status FROM offers WHERE id=?",
            (offer_id,),
        ).fetchone()
        if offer is None:
            raise Conflict("Offer is unavailable")
        resource, volunteer, quantity, expires_at, status = offer
        privileged = action in {"verify", "cancel", "expire"}
        if (privileged and not coordinator) or (not privileged and actor_id != volunteer):
            raise PermissionError("Actor cannot change this offer")
        previous = conn.execute(
            "SELECT actor_id FROM audit WHERE offer_id=? AND action=?", (offer_id, action)
        ).fetchone()
        if previous and previous[0] == actor_id:
            return status
        now = int(time.time())
        if action in {"cancel", "expire"}:
            if status not in {"offered", "accepted", "pending_verification"}:
                raise Conflict("Offer is closed")
            if action == "expire" and (status != "offered" or now < expires_at):
                raise Conflict("Offer is not eligible for expiry")
            target = "cancelled" if action == "cancel" else "expired"
        else:
            expected, target = allowed[action]
            if status != expected or (status == "offered" and now >= expires_at):
                raise Conflict("Offer is closed or expired")

        available_delta = reserved_delta = 0
        if action == "accept":
            available_delta, reserved_delta = -quantity, quantity
        elif action == "verify":
            reserved_delta = -quantity
        elif action == "cancel" and status != "offered":
            available_delta, reserved_delta = quantity, -quantity
        if available_delta or reserved_delta:
            updated = conn.execute(
                """UPDATE resources SET available=available+?, reserved=reserved+?
                WHERE id=? AND available+? >= 0 AND reserved+? >= 0""",
                (available_delta, reserved_delta, resource, available_delta, reserved_delta),
            )
            if updated.rowcount != 1:
                raise Conflict("Inventory is unavailable")
        if action == "submit" and notes is not None:
            conn.execute("UPDATE case_offers SET notes=? WHERE offer_id=?", (notes, offer_id))
        conn.execute("UPDATE offers SET status=? WHERE id=?", (target, offer_id))
        conn.execute("INSERT INTO audit VALUES (?, ?, ?, ?)", (offer_id, action, actor_id, now))
        return target
