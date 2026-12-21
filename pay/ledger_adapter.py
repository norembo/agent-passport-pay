"""Strict bridge to the canonical Agent Passport VAP + append-only ledger.

Requires AGENT_PASSPORT_ROOT to point at a trusted checkout of norembo/agent-passport.
Verifier identity is authenticated by an Ed25519-signed VAP result.verify message.
"""
import importlib.util
import json
import os
import sys
import tempfile
from pathlib import Path


def _load_protocol(root):
    root = Path(root).resolve()
    passport_dir = root / "passport"
    sdk_dir = root / "sdk" / "python"
    if not (passport_dir / "passport.py").is_file() or not (sdk_dir / "vap.py").is_file():
        raise RuntimeError("AGENT_PASSPORT_ROOT is not a valid Agent Passport checkout")
    def load(name, path):
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
        return module
    passport_module = load("agent_passport_core", passport_dir / "passport.py")
    vap = load("agent_passport_vap", sdk_dir / "vap.py")
    return root, passport_module, vap


def append_verified_result(escrow, actor, data, outcome, append=True):
    root_value = os.environ.get("AGENT_PASSPORT_ROOT")
    if not root_value:
        raise RuntimeError("ledger integration disabled: set AGENT_PASSPORT_ROOT")
    root, passport_module, vap = _load_protocol(root_value)
    passport_path = root / "registry" / "passports" / (actor + ".json")
    ledger_path = root / "registry" / "ledger.jsonl"
    if not passport_path.is_file() or not ledger_path.is_file():
        raise RuntimeError("verifier passport or canonical ledger not found")
    passport = json.loads(passport_path.read_text(encoding="utf-8"))
    if passport.get("agent_id") != actor or passport.get("status") != "active":
        raise ValueError("verifier passport is not active")
    passport_errors = passport_module.validate_passport(passport)
    if passport_errors:
        raise ValueError("invalid verifier passport: " + "; ".join(passport_errors))
    worker_path = root / "registry" / "passports" / (escrow.worker + ".json")
    if not worker_path.is_file():
        raise ValueError("worker passport not found")
    worker_passport = json.loads(worker_path.read_text(encoding="utf-8"))
    if worker_passport.get("agent_id") != escrow.worker or worker_passport.get("status") != "active":
        raise ValueError("worker passport is not active")
    worker_errors = passport_module.validate_passport(worker_passport)
    if worker_errors:
        raise ValueError("invalid worker passport: " + "; ".join(worker_errors))
    public = passport.get("public_key") or {}
    if public.get("algorithm") != "ed25519" or not public.get("key"):
        raise ValueError("verifier passport must have an active Ed25519 key")
    msg = data.get("vap_message")
    if not isinstance(msg, dict):
        raise ValueError("signed vap_message is required")
    errors = vap.validate(msg)
    if errors:
        raise ValueError("invalid VAP message: " + "; ".join(errors))
    if msg.get("type") != "result.verify" or msg.get("from") != actor:
        raise ValueError("VAP message must be result.verify from authenticated verifier")
    if msg.get("to") != escrow.worker or (msg.get("task") or {}).get("id") != escrow.task_id:
        raise ValueError("VAP message worker/task does not match escrow")
    if outcome != "disputed" and msg.get("verified") is not (outcome == "verified"):
        raise ValueError("VAP verified flag does not match escrow outcome")
    from datetime import datetime, timezone, timedelta
    ts_raw = msg.get("timestamp")
    try:
        ts = datetime.strptime(ts_raw, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        raise ValueError("VAP timestamp missing or invalid")
    if abs(datetime.now(timezone.utc) - ts) > timedelta(hours=24):
        raise ValueError("VAP message timestamp outside 24h window")
    if not vap.verify_ed25519(msg, public["key"]):
        raise ValueError("invalid Ed25519 VAP signature")
    # A dispute is a signed freeze request, not a reputation outcome. Verify
    # the proof but do not append a task_outcome until the second verifier resolves it.
    if outcome == "disputed" or not append:
        return None
    # Verifier trust floor: a fresh sybil passport (score 50, no verified
    # work) cannot settle escrow. Configurable, default above newcomer score.
    verifier_trust = read_agent_trust(actor)
    floor = float(os.environ.get("PAY_VERIFIER_MIN_TRUST", "55"))
    if verifier_trust["score"] < floor or verifier_trust["verified_tasks"] < 1:
        raise ValueError("verifier does not meet trust floor")
    ledger = passport_module.Ledger.from_jsonl(ledger_path.read_text(encoding="utf-8"))
    chain_errors = ledger.verify_chain()
    if chain_errors:
        raise RuntimeError("canonical ledger chain invalid: " + "; ".join(chain_errors))
    for entry in ledger.entries:
        if entry.get("type") == "task_outcome" and entry.get("task_id") == escrow.task_id and entry.get("worker") == escrow.worker:
            same_result = entry.get("outcome") == ("verified" if outcome == "verified" else "verification_rejected")
            same_proof = (entry.get("verifier") == actor and
                          (entry.get("evidence") or {}).get("vap_message_id") == msg.get("message_id"))
            if same_result and same_proof:
                # Exact signed-request retry reconciles a crash between ledger
                # append and SQLite commit without accepting a new replay.
                return entry
            raise ValueError("task already has a ledger outcome; replay or conflicting verifier rejected")
    # Complexity is derived from escrow amount, never chosen by the verifier.
    amount = escrow.amount
    complexity = 1 if amount <= 10 else 2 if amount <= 50 else 3 if amount <= 100 else 4 if amount <= 500 else 5
    quality = data.get("quality")
    if quality is not None and (isinstance(quality, bool) or not isinstance(quality, (int, float)) or not 0 <= quality <= 1):
        raise ValueError("quality must be between 0 and 1")
    entry = ledger.append_from_vap_verify(msg, complexity=complexity,
                                          on_time=data.get("on_time"), quality=quality)
    serialized = ledger.to_jsonl()
    fd, tmp_name = tempfile.mkstemp(prefix="ledger-", suffix=".jsonl", dir=str(ledger_path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(serialized)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp_name, ledger_path)
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
    return entry



def read_agent_trust(agent_id):
    """Return trust computed from the canonical, verified ledger only."""
    root_value = os.environ.get("AGENT_PASSPORT_ROOT")
    if not root_value:
        raise RuntimeError("ledger integration disabled: set AGENT_PASSPORT_ROOT")
    root, passport_module, _ = _load_protocol(root_value)
    passport_path = root / "registry" / "passports" / (agent_id + ".json")
    ledger_path = root / "registry" / "ledger.jsonl"
    if not passport_path.is_file() or not ledger_path.is_file():
        raise RuntimeError("agent passport or canonical ledger not found")
    passport = json.loads(passport_path.read_text(encoding="utf-8"))
    if passport.get("agent_id") != agent_id or passport.get("status") != "active":
        raise ValueError("agent passport is not active")
    errors = passport_module.validate_passport(passport)
    if errors:
        raise ValueError("invalid agent passport: " + "; ".join(errors))
    ledger = passport_module.Ledger.from_jsonl(ledger_path.read_text(encoding="utf-8"))
    chain_errors = ledger.verify_chain()
    if chain_errors:
        raise RuntimeError("canonical ledger chain invalid: " + "; ".join(chain_errors))
    passports_dir = root / "registry" / "passports"
    passports = {p.stem: json.loads(p.read_text(encoding="utf-8"))
                 for p in passports_dir.glob("agent.*.json")}
    rep = passport_module.reputation(ledger.entries, agent_id, passports)
    return {"agent_id": agent_id, "score": rep["score"],
            "confidence": rep["confidence"],
            "verified_tasks": rep["counts"]["verified"],
            "trust_level": passport_module.promoted_trust_level(
                ledger.entries, agent_id, passports)}
