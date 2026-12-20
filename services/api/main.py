"""Local workflow API with fictional Jaipur demo identities."""
from contextlib import closing, contextmanager
import json
import os
from pathlib import Path
import secrets
import time
from typing import Annotated, Literal

from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import FileResponse
from services.api.models import CaseRef, Completion, Report, Review

from services.allocator.engine import preview, urgency
from services.api.inventory import Conflict, connect, initialize, transition

DB = os.environ.get("PAWSHIELD_DEMO_DB", "pawshield.sqlite")
app = FastAPI(title="PawShield AI — local demo")
Actor = Annotated[str, Header(alias="X-Demo-Actor")]
RESOURCE = dict(id="jaipur-kit", type="kit", species=["dog", "cat"], capacity=8,
                location=(26.917, 75.803))
VOLUNTEER = dict(id="demo-volunteer", verified=True, tasks=["kit"],
                 availability=1, reliability=.8, location=(26.921, 75.809))


@app.on_event("startup")
def startup():
    initialize(DB)
    with closing(connect(DB)) as conn, conn:
        conn.execute("CREATE TABLE IF NOT EXISTS cases(id TEXT PRIMARY KEY, body TEXT NOT NULL)")
        conn.execute("""CREATE TABLE IF NOT EXISTS case_offers(
                     case_id TEXT NOT NULL REFERENCES cases(id),
                     offer_id TEXT PRIMARY KEY REFERENCES offers(id), notes TEXT)""")
        conn.execute("CREATE INDEX IF NOT EXISTS offers_by_case ON case_offers(case_id)")
        conn.execute("INSERT OR IGNORE INTO resources VALUES (?, 8, 0)", (RESOURCE["id"],))


@contextmanager
def transaction():
    with closing(connect(DB)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        yield conn


def require(actor, expected):
    if actor != expected:
        raise HTTPException(403, "This action requires the corresponding demo identity")


def load_case(conn, key):
    row = conn.execute("SELECT body FROM cases WHERE id=?", (key,)).fetchone()
    if not row:
        raise HTTPException(404, "Case not found")
    case = json.loads(row[0])
    offer = conn.execute(
        """SELECT o.id,o.status,o.expires_at FROM offers o JOIN case_offers c ON c.offer_id=o.id
           WHERE c.case_id=? ORDER BY c.rowid DESC LIMIT 1""", (key,)
    ).fetchone()
    if offer and offer[1] not in {"declined", "cancelled", "expired"}:
        case["status"] = offer[1]
        case["offer_id"] = offer[0]
    return case


@app.get("/")
def home():
    return FileResponse(Path(__file__).resolve().parents[2] / "apps/web/index.html")


@app.get("/config.js")
def frontend_config():
    return FileResponse(Path(__file__).resolve().parents[2] / "apps/web/config.js",
                        media_type="application/javascript")


@app.get("/api/health")
def health():
    return {"status": "ok", "mode": "local-demo"}


@app.post("/api/cases", status_code=201)
def report(data: Report):
    key = secrets.token_urlsafe(16)
    case = data.model_dump(exclude={"latitude", "longitude"})
    case.update(id=key, location=(data.latitude, data.longitude), status="new",
                urgency=urgency(data.flags), task="kit", created_at=int(time.time()))
    with transaction() as conn:
        conn.execute("INSERT INTO cases VALUES (?,?)", (key, json.dumps(case)))
    return {"id": key, "status": "new"}


@app.get("/api/cases/{key}")
def tracking(key: str):
    with closing(connect(DB)) as conn:
        case = load_case(conn, key)
    return {"id": key, "status": case["status"]}


@app.get("/api/cases")
def cases(actor: Actor):
    require(actor, "demo-coordinator")
    with closing(connect(DB)) as conn:
        return [load_case(conn, row[0]) for row in conn.execute("SELECT id FROM cases ORDER BY rowid DESC")]


@app.patch("/api/cases/{key}/review")
def review(key: str, data: Review, actor: Actor):
    require(actor, "demo-coordinator")
    with transaction() as conn:
        case = load_case(conn, key)
        if case["status"] != "new":
            raise HTTPException(409, "Case has already been reviewed")
        case["status"] = data.status
        conn.execute("UPDATE cases SET body=? WHERE id=?", (json.dumps(case), key))
    return case


def inventory(conn):
    available, reserved = conn.execute("SELECT available,reserved FROM resources WHERE id=?",
                                       (RESOURCE["id"],)).fetchone()
    return {**RESOURCE, "available": available, "reserved": reserved}


@app.get("/api/resources")
def resources(actor: Actor):
    require(actor, "demo-coordinator")
    with closing(connect(DB)) as conn:
        return [inventory(conn)]


@app.post("/api/matches/preview")
def matches(data: CaseRef, actor: Actor):
    require(actor, "demo-coordinator")
    with closing(connect(DB)) as conn:
        return preview(load_case(conn, data.case_id), [inventory(conn)], [VOLUNTEER], authorized=True)


@app.post("/api/assignments", status_code=201)
def offer(data: CaseRef, actor: Actor):
    require(actor, "demo-coordinator")
    key = secrets.token_urlsafe(16)
    expiry = int(time.time()) + 900
    with transaction() as conn:
        case = load_case(conn, data.case_id)
        current = case.get("offer_id")
        if case["status"] == "offered":
            expired = conn.execute("UPDATE offers SET status='expired' WHERE id=? AND expires_at<=?",
                                   (current, int(time.time()))).rowcount
            if expired:
                conn.execute("INSERT INTO audit VALUES (?, 'expire', ?, ?)", (current, actor, int(time.time())))
                case = load_case(conn, data.case_id)
        options = preview(case, [inventory(conn)], [VOLUNTEER], authorized=True)["ranked"]
        if not options:
            raise HTTPException(409, "Case has an active assignment or no feasible match")
        pick = options[0]
        conn.execute("INSERT INTO offers VALUES (?,?,?,?,?,'offered')",
                     (key, pick["resource_id"], pick["volunteer_id"], pick["quantity"], expiry))
        conn.execute("INSERT INTO case_offers VALUES (?,?,NULL)", (case["id"], key))
        conn.execute("INSERT INTO audit VALUES (?, 'offer', ?, ?)", (key, actor, int(time.time())))
    return {"id": key, "expires_at": expiry, "status": "offered"}


@app.get("/api/assignments")
def assignments(actor: Actor):
    if actor not in {"demo-volunteer", "demo-coordinator"}:
        raise HTTPException(403, "Unknown demo identity")
    with closing(connect(DB)) as conn:
        return [
            dict(id=key, status=status, expires_at=expires, area=area, notes=notes)
            for key, status, expires, area, notes in conn.execute(
                """SELECT o.id,o.status,o.expires_at,json_extract(c.body,'$.area'),l.notes
                   FROM offers o JOIN case_offers l ON o.id=l.offer_id JOIN cases c ON l.case_id=c.id
                   WHERE o.volunteer_id=? OR ?='demo-coordinator' ORDER BY l.rowid DESC""",
                (actor, actor),
            )
        ]


@app.post("/api/assignments/{key}/{action}")
def change(key: str, action: Literal["accept", "decline", "cancel", "complete", "verify"],
           actor: Actor, evidence: Completion | None = None):
    privileged = action in {"cancel", "verify"}
    require(actor, "demo-coordinator" if privileged else "demo-volunteer")
    if action == "complete" and evidence is None:
        raise HTTPException(422, "Completion notes are required")
    try:
        status = transition(DB, key, actor, "submit" if action == "complete" else action,
                            coordinator=privileged, notes=evidence.notes if evidence and action == "complete" else None)
    except Conflict as error:
        raise HTTPException(409, str(error)) from error
    return {"id": key, "status": status}


@app.get("/api/dashboard/metrics")
def metrics(actor: Actor):
    return {status: sum(case["status"] == status for case in rows)
            for rows in [cases(actor)]
            for status in ("new", "approved", "offered", "accepted", "pending_verification", "completed")}
