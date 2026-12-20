"""Escrow released only on verified work. Concept module, no real money."""
from dataclasses import dataclass, field

@dataclass
class Escrow:
    task_id: str
    buyer: str
    worker: str
    amount: float
    min_trust_score: float = 50.0
    human_approval_limit: float = 100.0
    status: str = "held"  # held -> released | refunded | disputed
    history: list = field(default_factory=list)

    def can_start(self, worker_score: float) -> bool:
        return self.status == "held" and worker_score >= self.min_trust_score

    def verify_and_release(self, verifier: str, outcome: str,
                           human_approved: bool = False) -> str:
        if self.status != "held":
            raise ValueError(f"escrow not held: {self.status}")
        if verifier == self.worker:
            raise ValueError("self-verification rejected")
        if outcome == "verified":
            if self.amount > self.human_approval_limit and not human_approved:
                self.status = "disputed"
                self.history.append(("awaiting_human_approval", verifier))
                return self.status
            self.status = "released"
        elif outcome == "rejected":
            self.status = "refunded"
        else:
            self.status = "disputed"
        self.history.append((self.status, verifier))
        return self.status

def credit_limit(trust_score: float, verified_tasks: int) -> float:
    """Agent credit limit derived from trust: score x verified history."""
    if verified_tasks == 0:
        return 0.0
    return round(max(0.0, trust_score - 50.0) * verified_tasks, 2)
