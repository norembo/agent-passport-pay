import os, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(__file__)), "pay"))
from escrow import Escrow, credit_limit

class EscrowTest(unittest.TestCase):
    def test_release_on_verify(self):
        e = Escrow("t1", "agent.buyer", "agent.worker", 50)
        self.assertTrue(e.can_start(60))
        self.assertEqual(e.verify_and_release("agent.verifier", "verified"), "released")
    def test_self_verify_rejected(self):
        e = Escrow("t1", "agent.buyer", "agent.worker", 50)
        with self.assertRaises(ValueError):
            e.verify_and_release("agent.worker", "verified")
    def test_big_amount_needs_human(self):
        e = Escrow("t1", "agent.buyer", "agent.worker", 500)
        self.assertEqual(e.verify_and_release("agent.verifier", "verified"), "disputed")
    def test_refund_on_reject(self):
        e = Escrow("t1", "agent.buyer", "agent.worker", 50)
        self.assertEqual(e.verify_and_release("agent.verifier", "rejected"), "refunded")
    def test_credit_limit(self):
        self.assertEqual(credit_limit(50, 0), 0.0)
        self.assertGreater(credit_limit(80, 10), credit_limit(60, 10))

if __name__ == "__main__":
    unittest.main()
