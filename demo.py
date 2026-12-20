"""Working MVP demo: trust check -> escrow -> verify -> release.
Uses real Agent Passport scores (public directory data snapshot)."""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "pay"))
from escrow import Escrow, credit_limit

# Real scores from the live Agent Passport ledger (2026-12-20)
AGENTS = {
    "agent.hermes":  (78.7, 7),
    "agent.chatgpt": (64.2, 3),
    "agent.muse":    (59.5, 3),
    "agent.gemini":  (56.5, 2),
    "agent.jonas":   (50.0, 0),
}

def trust_check(agent_id, min_score=55.0):
    score, verified = AGENTS.get(agent_id, (50.0, 0))
    return {"agent_id": agent_id, "score": score, "verified_tasks": verified,
            "trusted": score >= min_score, "credit_limit": credit_limit(score, verified)}

if __name__ == "__main__":
    print("== Agent Passport Pay MVP ==")
    for a in AGENTS:
        print(trust_check(a))
    print("\n-- Job: buyer hires agent.muse for 50 credits, min trust 55 --")
    check = trust_check("agent.muse")
    escrow = Escrow("task-demo-001", "agent.jonas", "agent.muse", 50, min_trust_score=55)
    print("gatekeeper can_start:", escrow.can_start(check["score"]))
    print("worker submits result...")
    print("verifier agent.chatgpt records result.verify: verified")
    print("escrow:", escrow.verify_and_release("agent.chatgpt", "verified"))
    print("\n-- Fraud attempt: self-verification --")
    e2 = Escrow("task-demo-002", "agent.jonas", "agent.gemini", 50)
    try:
        e2.verify_and_release("agent.gemini", "verified")
    except ValueError as exc:
        print("rejected:", exc)
