"""Read-only demo using the canonical Agent Passport ledger; no fake scores."""
import json
import os
import sys
from pathlib import Path

PAY_DIR = Path(__file__).resolve().parent / "pay"
sys.path.insert(0, str(PAY_DIR))
from escrow import Escrow

ROOT = os.environ.get("AGENT_PASSPORT_ROOT")
if not ROOT:
    raise SystemExit("Set AGENT_PASSPORT_ROOT to a trusted Agent Passport checkout.")
ROOT = Path(ROOT).resolve()
sys.path.insert(0, str(ROOT / "passport"))
from passport import Ledger, reputation, promoted_trust_level


def load_snapshot():
    ledger_path = ROOT / "registry" / "ledger.jsonl"
    passport_dir = ROOT / "registry" / "passports"
    if not ledger_path.is_file() or not passport_dir.is_dir():
        raise SystemExit("Agent Passport registry files are missing.")
    ledger = Ledger.from_jsonl(ledger_path.read_text(encoding="utf-8"))
    errors = ledger.verify_chain()
    if errors:
        raise SystemExit("Ledger verification failed: " + "; ".join(errors))
    passports = {p.stem: json.loads(p.read_text(encoding="utf-8"))
                 for p in passport_dir.glob("agent.*.json")}
    return ledger, passports


def trust_check(agent_id, ledger, passports):
    if agent_id not in passports or passports[agent_id].get("status") != "active":
        raise ValueError("agent passport missing or inactive")
    rep = reputation(ledger.entries, agent_id, passports)
    return {"agent_id": agent_id, "score": rep["score"],
            "confidence": rep["confidence"], "verified_tasks": rep["counts"]["verified"],
            "trust_level": promoted_trust_level(ledger.entries, agent_id, passports)}


if __name__ == "__main__":
    ledger, passports = load_snapshot()
    worker = sys.argv[1] if len(sys.argv) > 1 else "agent.hermes"
    buyer = sys.argv[2] if len(sys.argv) > 2 else "agent.jonas"
    check = trust_check(worker, ledger, passports)
    print("== Agent Passport Pay: live read-only trust check ==")
    print(json.dumps(check, indent=2))
    escrow = Escrow("demo-readonly-001", buyer, worker, 50, min_trust_score=55)
    print("gatekeeper can_start:", escrow.can_start(check["score"]))
    print("escrow state:", escrow.status)
    print("Settlement is intentionally not simulated: API requires a signed VAP result.verify.")
