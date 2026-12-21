import os
import sys
import unittest
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(__file__)), "pay"))
from escrow import Escrow, credit_limit


class EscrowTest(unittest.TestCase):
    def make(self, amount=50):
        return Escrow("task-1", "agent.buyer", "agent.worker", amount)

    def test_release_requires_independent_verifier(self):
        e = self.make()
        self.assertTrue(e.can_start(60))
        self.assertEqual(e.verify_and_release("agent.verifier", "verified"), "released")

    def test_buyer_and_worker_cannot_verify(self):
        for actor in ("agent.buyer", "agent.worker"):
            with self.subTest(actor=actor), self.assertRaises(ValueError):
                self.make().verify_and_release(actor, "verified")

    def test_invalid_amounts_rejected(self):
        for amount in (0, -1, float("nan"), float("inf"), "-inf", "bad"):
            with self.subTest(amount=amount), self.assertRaises(ValueError):
                self.make(amount)

    def test_invalid_outcome_rejected_without_state_change(self):
        e = self.make()
        with self.assertRaises(ValueError):
            e.verify_and_release("agent.verifier", "maybe")
        self.assertEqual(e.status, "held")

    def test_large_amount_waits_for_separate_human_approval(self):
        e = self.make(500)
        self.assertEqual(e.verify_and_release("agent.verifier", "verified"), "awaiting_human")
        with self.assertRaises(ValueError):
            e.approve_human(True, "agent.verifier")
        with self.assertRaises(ValueError):
            e.approve_human("yes", "human.operator")
        self.assertEqual(e.approve_human(True, "human.operator"), "released")

    def test_human_can_reject_pending_release(self):
        e = self.make(500)
        e.verify_and_release("agent.verifier", "verified")
        self.assertEqual(e.approve_human(False, "human.operator"), "refunded")

    def test_dispute_requires_second_independent_verifier(self):
        e = self.make()
        self.assertEqual(e.verify_and_release("agent.verifier", "disputed"), "disputed")
        with self.assertRaises(ValueError):
            e.resolve_dispute("agent.verifier", "verified")
        self.assertEqual(e.resolve_dispute("agent.second", "verified"), "released")

    def test_dispute_can_refund(self):
        e = self.make()
        e.verify_and_release("agent.verifier", "disputed")
        self.assertEqual(e.resolve_dispute("agent.second", "rejected"), "refunded")

    def test_credit_limit_validates_inputs(self):
        self.assertEqual(credit_limit(50, 0), 0.0)
        self.assertGreater(credit_limit(80, 10), credit_limit(60, 10))
        with self.assertRaises(ValueError):
            credit_limit(float("nan"), 2)
        with self.assertRaises(ValueError):
            credit_limit(80, -1)


if __name__ == "__main__":
    unittest.main()
