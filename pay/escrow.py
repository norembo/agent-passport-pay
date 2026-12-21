"""Fail-closed escrow state machine. No payment processor is connected."""
from dataclasses import dataclass, field
import math
import re

AGENT_ID = re.compile(r"^agent\.[a-z0-9_-]+$")
OUTCOMES = {"verified", "rejected", "disputed"}


@dataclass
class Escrow:
    task_id: str
    buyer: str
    worker: str
    amount: float
    min_trust_score: float = 50.0
    human_approval_limit: float = 100.0
    status: str = "held"
    history: list = field(default_factory=list)
    pending_outcome: str | None = None
    first_verifier: str | None = None
    pending_proof: dict | None = None

    def __post_init__(self):
        for field_name, value in (("task_id", self.task_id), ("buyer", self.buyer), ("worker", self.worker)):
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{field_name} is required")
        if not AGENT_ID.fullmatch(self.buyer) or not AGENT_ID.fullmatch(self.worker):
            raise ValueError("buyer and worker must be valid agent IDs")
        if self.buyer == self.worker:
            raise ValueError("buyer and worker must be different")
        self.amount = self._positive_finite(self.amount, "amount")
        self.min_trust_score = self._finite_range(self.min_trust_score, 0, 100, "min_trust_score")
        self.human_approval_limit = self._positive_finite(self.human_approval_limit, "human_approval_limit")

    @staticmethod
    def _positive_finite(value, name):
        if isinstance(value, bool):
            raise ValueError(f"{name} must be a finite positive number")
        try:
            value = float(value)
        except (TypeError, ValueError):
            raise ValueError(f"{name} must be a finite positive number")
        if not math.isfinite(value) or value <= 0:
            raise ValueError(f"{name} must be a finite positive number")
        return value

    @staticmethod
    def _finite_range(value, low, high, name):
        try:
            value = float(value)
        except (TypeError, ValueError):
            raise ValueError(f"{name} must be between {low} and {high}")
        if not math.isfinite(value) or not low <= value <= high:
            raise ValueError(f"{name} must be between {low} and {high}")
        return value

    def can_start(self, worker_score: float) -> bool:
        try:
            score = self._finite_range(worker_score, 0, 100, "worker_score")
        except ValueError:
            return False
        return self.status == "held" and score >= self.min_trust_score

    def verify_and_release(self, verifier: str, outcome: str) -> str:
        if self.status != "held":
            raise ValueError(f"escrow not held: {self.status}")
        self._check_verifier(verifier)
        if outcome not in OUTCOMES:
            raise ValueError("outcome must be verified, rejected, or disputed")
        self.first_verifier = verifier
        if outcome == "rejected":
            self.status = "refunded"
        elif outcome == "disputed":
            self.status = "disputed"
        elif self.amount > self.human_approval_limit:
            self.pending_outcome = "verified"
            self.status = "awaiting_human"
        else:
            self.status = "released"
        self.history.append({"event": self.status, "actor": verifier, "outcome": outcome})
        return self.status

    def resolve_dispute(self, verifier: str, outcome: str) -> str:
        if self.status != "disputed":
            raise ValueError("escrow is not disputed")
        self._check_verifier(verifier)
        if verifier == self.first_verifier:
            raise ValueError("dispute requires a second independent verifier")
        if outcome not in {"verified", "rejected"}:
            raise ValueError("resolution must be verified or rejected")
        if outcome == "verified" and self.amount > self.human_approval_limit:
            self.pending_outcome = "verified"
            self.status = "awaiting_human"
        else:
            self.status = "released" if outcome == "verified" else "refunded"
        self.history.append({"event": "dispute_resolution", "actor": verifier,
                             "outcome": outcome, "status": self.status})
        return self.status

    def approve_human(self, approved: bool, approver: str) -> str:
        if self.status != "awaiting_human" or self.pending_outcome != "verified":
            raise ValueError("no human approval is pending")
        if not isinstance(approved, bool):
            raise ValueError("approved must be a boolean")
        if not isinstance(approver, str) or not approver.startswith("human."):
            raise ValueError("human approval must come from an authenticated human principal")
        if approved is not True:
            self.status = "refunded"
            self.pending_outcome = None
            self.history.append({"event": "human_rejected", "actor": approver})
        else:
            self.status = "released"
            self.pending_outcome = None
            self.history.append({"event": "human_approved", "actor": approver})
        return self.status

    def _check_verifier(self, verifier):
        if not isinstance(verifier, str) or not AGENT_ID.fullmatch(verifier):
            raise ValueError("invalid verifier agent ID")
        if verifier in {self.worker, self.buyer}:
            raise ValueError("verifier must be independent from buyer and worker")


def credit_limit(trust_score: float, verified_tasks: int) -> float:
    score = Escrow._finite_range(trust_score, 0, 100, "trust_score")
    if isinstance(verified_tasks, bool) or not isinstance(verified_tasks, int) or verified_tasks < 0:
        raise ValueError("verified_tasks must be a non-negative integer")
    return round(max(0.0, score - 50.0) * verified_tasks, 2)
