"""Authenticated, SQLite-backed Agent Passport Pay API.

This is an escrow coordination MVP, not a payment processor. Bind only to
localhost/reverse proxy with HTTPS. Configure AGENT_TOKENS as a JSON mapping
of agent IDs to high-entropy bearer tokens and HUMAN_APPROVAL_TOKEN separately.
"""
import json
import os
import fcntl
import hashlib
import hmac as hmac_mod
import re
import sqlite3
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs

sys.path.insert(0, os.path.dirname(__file__))
from escrow import Escrow, credit_limit
from ledger_adapter import append_verified_result, read_agent_trust

DB_PATH = os.environ.get("PAY_DB_PATH", os.path.join(os.path.dirname(__file__), "pay.sqlite3"))
MAX_BODY = 64 * 1024
TASK_ID = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")


def configured_min_trust_score():
    try:
        return Escrow._finite_range(os.environ.get("PAY_MIN_TRUST_SCORE", "50"), 0, 100, "PAY_MIN_TRUST_SCORE")
    except ValueError as exc:
        raise RuntimeError("invalid PAY_MIN_TRUST_SCORE configuration") from exc


def configured_human_approval_limit():
    try:
        return Escrow._positive_finite(os.environ.get("PAY_HUMAN_APPROVAL_LIMIT", "100"), "PAY_HUMAN_APPROVAL_LIMIT")
    except ValueError as exc:
        raise RuntimeError("invalid PAY_HUMAN_APPROVAL_LIMIT configuration") from exc


def agent_tokens():
    try:
        value = json.loads(os.environ.get("AGENT_TOKENS", "{}"))
    except json.JSONDecodeError:
        raise RuntimeError("AGENT_TOKENS must be valid JSON")
    if not isinstance(value, dict) or not value:
        return {}
    if any(not isinstance(k, str) or not k.startswith("agent.") or not isinstance(v, str) or len(v) < 32
           for k, v in value.items()):
        raise RuntimeError("AGENT_TOKENS must map agent IDs to tokens of at least 32 characters")
    return value


def connect():
    db = sqlite3.connect(DB_PATH, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute("""CREATE TABLE IF NOT EXISTS escrows (
        task_id TEXT PRIMARY KEY, payload TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    )""")
    return db


def _payload_key():
    key = os.environ.get("PAY_PAYLOAD_HMAC_KEY", "")
    return key.encode() if len(key) >= 32 else None


def encode(e):
    body = json.dumps(e.__dict__, separators=(",", ":"), allow_nan=False)
    key = _payload_key()
    if key:
        sig = hmac_mod.new(key, body.encode(), hashlib.sha256).hexdigest()
        return json.dumps({"body": body, "sig": sig}, separators=(",", ":"))
    return body


def decode(payload):
    data = json.loads(payload)
    if isinstance(data, dict) and "sig" in data and "body" in data:
        key = _payload_key()
        if not key:
            raise ValueError("payload HMAC key not configured")
        expected = hmac_mod.new(key, data["body"].encode(), hashlib.sha256).hexdigest()
        if not hmac_mod.compare_digest(expected, data["sig"]):
            raise ValueError("payload integrity check failed")
        data = json.loads(data["body"])
    elif _payload_key():
        raise ValueError("unsigned payload rejected")
    return Escrow(**data)


class Handler(BaseHTTPRequestHandler):
    def _json(self, code, obj):
        body = json.dumps(obj, allow_nan=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _body(self):
        raw_length = self.headers.get("Content-Length")
        if raw_length is None or not raw_length.isdigit():
            raise ValueError("valid Content-Length required")
        length = int(raw_length)
        if length <= 0 or length > MAX_BODY:
            raise ValueError("request body size invalid")
        raw = self.rfile.read(length)
        if len(raw) != length:
            raise ValueError("incomplete request body")
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError("JSON object required")
        return data

    def _identity(self):
        header = self.headers.get("Authorization", "")
        if not header.startswith("Bearer "):
            return None
        token = header[7:]
        for agent, expected in agent_tokens().items():
            if __import__("hmac").compare_digest(token, expected):
                return ("agent", agent)
        human = os.environ.get("HUMAN_APPROVAL_TOKEN", "")
        if human and len(human) >= 32 and __import__("hmac").compare_digest(token, human):
            return ("human", "human.operator")
        return None

    def _require_identity(self):
        identity = self._identity()
        if identity is None:
            self._json(401, {"error": "unauthorized"})
        return identity

    def _load(self, task_id):
        with connect() as db:
            row = db.execute("SELECT payload FROM escrows WHERE task_id=?", (task_id,)).fetchone()
        return decode(row["payload"]) if row else None

    def _save_new(self, escrow):
        with connect() as db:
            db.execute("INSERT INTO escrows(task_id,payload) VALUES(?,?)",
                       (escrow.task_id, encode(escrow)))

    def _save(self, escrow, previous_status):
        with connect() as db:
            cur = db.execute("UPDATE escrows SET payload=? WHERE task_id=? AND json_extract(payload,'$.status')=?",
                             (encode(escrow), escrow.task_id, previous_status))
            if cur.rowcount != 1:
                raise ValueError("escrow state changed; retry after reload")

    def do_POST(self):
        # Serialize state transitions and canonical-ledger writes across threads
        # and processes sharing this SQLite database on the same host.
        lock_path = DB_PATH + ".api.lock"
        Path(lock_path).parent.mkdir(parents=True, exist_ok=True)
        with open(lock_path, "a+", encoding="utf-8") as lock_file:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
            try:
                return self._do_POST_locked()
            finally:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)

    def _do_POST_locked(self):
        identity = self._require_identity()
        if identity is None:
            return
        try:
            data = self._body()
            if self.path == "/escrow":
                role, actor = identity
                if role != "agent":
                    return self._json(403, {"error": "agent_identity_required"})
                task_id = data.get("task_id")
                worker = data.get("worker")
                if not isinstance(task_id, str) or not TASK_ID.fullmatch(task_id):
                    raise ValueError("invalid task_id")
                if not isinstance(worker, str):
                    raise ValueError("worker is required")
                trust = read_agent_trust(worker)
                requested_min = Escrow._finite_range(data.get("min_trust_score", configured_min_trust_score()), 0, 100, "min_trust_score")
                effective_min = max(configured_min_trust_score(), requested_min)
                escrow = Escrow(task_id, actor, worker, data.get("amount"),
                                effective_min, configured_human_approval_limit())
                with connect() as db:
                    rows = db.execute("SELECT payload FROM escrows").fetchall()
                held_total = 0.0
                for row in rows:
                    other = decode(row["payload"])
                    if other.buyer == actor and other.worker == worker and other.status in {"held", "awaiting_human", "disputed"}:
                        held_total += other.amount
                if held_total + escrow.amount > configured_human_approval_limit():
                    escrow.human_approval_limit = min(escrow.human_approval_limit, escrow.amount - 0.01) if escrow.amount > 0.01 else escrow.human_approval_limit
                if not escrow.can_start(trust["score"]):
                    raise ValueError("worker does not meet trust threshold")
                try:
                    self._save_new(escrow)
                except sqlite3.IntegrityError:
                    return self._json(409, {"error": "duplicate_task_id"})
                return self._json(201, {"task_id": task_id, "status": escrow.status})
            parts = urlparse(self.path).path.strip("/").split("/")
            if len(parts) != 3 or parts[0] != "escrow":
                return self._json(404, {"error": "not_found"})
            task_id, action = parts[1], parts[2]
            escrow = self._load(task_id)
            if escrow is None:
                return self._json(404, {"error": "escrow_not_found"})
            role, actor = identity
            previous = escrow.status
            if action == "verify":
                if role != "agent":
                    return self._json(403, {"error": "agent_verifier_required"})
                if escrow.status != "held":
                    raise ValueError(f"escrow not held: {escrow.status}")
                outcome = data.get("outcome")
                escrow._check_verifier(actor)
                if outcome not in {"verified", "rejected", "disputed"}:
                    raise ValueError("outcome must be verified, rejected, or disputed")
                # All verifier decisions require signed VAP proof. For large
                # verified escrows the ledger append is deferred until human
                # approval, so reputation is never granted on a refund.
                if outcome == "verified":
                    trust_now = read_agent_trust(escrow.worker)
                    if trust_now["score"] < escrow.min_trust_score:
                        raise ValueError("worker trust fell below threshold")
                defer = outcome == "verified" and escrow.amount > escrow.human_approval_limit
                append_verified_result(escrow, actor, data, outcome, append=not defer)
                status = escrow.verify_and_release(actor, outcome)
                if defer and status == "awaiting_human":
                    escrow.pending_proof = {"actor": actor, "data": data}
            elif action == "resolve":
                if role != "agent":
                    return self._json(403, {"error": "agent_verifier_required"})
                if escrow.status != "disputed":
                    raise ValueError("escrow is not disputed")
                outcome = data.get("outcome")
                escrow._check_verifier(actor)
                if actor == escrow.first_verifier:
                    raise ValueError("dispute requires a second independent verifier")
                if outcome not in {"verified", "rejected"}:
                    raise ValueError("resolution must be verified or rejected")
                defer = outcome == "verified" and escrow.amount > escrow.human_approval_limit
                append_verified_result(escrow, actor, data, outcome, append=not defer)
                status = escrow.resolve_dispute(actor, outcome)
                if defer and status == "awaiting_human":
                    escrow.pending_proof = {"actor": actor, "data": data}
            elif action == "human-approval":
                if role != "human":
                    return self._json(403, {"error": "human_approval_required"})
                if data.get("approved") is True and escrow.pending_proof:
                    proof = escrow.pending_proof
                    append_verified_result(escrow, proof["actor"], proof["data"], "verified")
                status = escrow.approve_human(data.get("approved"), actor)
                escrow.pending_proof = None
            else:
                return self._json(404, {"error": "not_found"})
            self._save(escrow, previous)
            return self._json(200, {"task_id": task_id, "status": status})
        except (ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
            return self._json(400, {"error": str(exc)})
        except (sqlite3.Error, RuntimeError) as exc:
            return self._json(503, {"error": "storage_or_configuration_error", "detail": "see server logs"})

    def do_GET(self):
        identity = self._require_identity()
        if identity is None:
            return
        u = urlparse(self.path)
        if u.path.startswith("/escrow/"):
            task_id = u.path.split("/")[2]
            escrow = self._load(task_id)
            if escrow is None:
                return self._json(404, {"error": "escrow_not_found"})
            if identity[0] == "agent" and identity[1] not in {escrow.buyer, escrow.worker}:
                return self._json(403, {"error": "forbidden"})
            if identity[0] == "human" and escrow.status != "awaiting_human":
                return self._json(403, {"error": "human_can_only_view_pending_approvals"})
            return self._json(200, escrow.__dict__)
        if u.path.startswith("/credit/"):
            if identity[0] != "agent":
                return self._json(403, {"error": "agent_identity_required"})
            agent_id = u.path.split("/")[2]
            if agent_id != identity[1]:
                return self._json(403, {"error": "cannot_query_other_agent"})
            try:
                trust = read_agent_trust(agent_id)
                result = credit_limit(trust["score"], trust["verified_tasks"])
            except ValueError as exc:
                return self._json(400, {"error": str(exc)})
            except (RuntimeError, sqlite3.Error) as exc:
                return self._json(503, {"error": "ledger_unavailable", "detail": "see server logs"})
            return self._json(200, {"agent_id": agent_id, "credit_limit": result,
                                    "score": trust["score"],
                                    "verified_tasks": trust["verified_tasks"],
                                    "trust_level": trust["trust_level"]})
        return self._json(404, {"error": "not_found"})

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", int(os.environ.get("PAY_PORT", "8791"))), Handler).serve_forever()
