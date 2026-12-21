"""Demo of the escrow state machine (no ledger, no real money).
Full settlement requires signed VAP proof via the API; see README."""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "pay"))
from escrow import Escrow, credit_limit

if __name__ == "__main__":
    print("== Agent Passport Pay escrow demo ==")
    e = Escrow("task-demo-001", "agent.buyer", "agent.worker", 50, min_trust_score=55)
    print("can_start score 59.5:", e.can_start(59.5))
    print("independent verifier verified ->", e.verify_and_release("agent.verifier", "verified"))
    big = Escrow("task-demo-002", "agent.buyer", "agent.worker", 500)
    print("big amount verified ->", big.verify_and_release("agent.verifier", "verified"))
    print("human approves ->", big.approve_human(True, "human.operator"))
    print("credit limit hermes:", credit_limit(78.7, 7))
