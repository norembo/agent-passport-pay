import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
sys_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "pay")
import sys
sys.path.insert(0, sys_path)
import api
from http.server import HTTPServer


class ApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        api.DB_PATH = os.path.join(cls.tmp.name, "test.sqlite3")
        api.read_agent_trust = lambda agent_id: {"agent_id": agent_id, "score": 70.0, "confidence": 0.8, "verified_tasks": 5, "trust_level": "verified"}
        os.environ["AGENT_TOKENS"] = json.dumps({
            "agent.buyer": "b" * 40, "agent.worker": "w" * 40,
            "agent.verifier": "v" * 40, "agent.second": "s" * 40
        })
        os.environ["HUMAN_APPROVAL_TOKEN"] = "h" * 40
        os.environ.pop("AGENT_PASSPORT_ROOT", None)
        cls.srv = HTTPServer(("127.0.0.1", 0), api.Handler)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.tmp.cleanup()

    def call(self, method, path, data=None, token=None):
        raw = json.dumps(data).encode() if data is not None else None
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = "Bearer " + token
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}",
                                     method=method, data=raw, headers=headers)
        try:
            with urllib.request.urlopen(req) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read())

    def test_mutations_require_authentication(self):
        code, body = self.call("POST", "/escrow", {"task_id": "t-unauth",
            "worker": "agent.worker", "amount": 10})
        self.assertEqual(code, 401)
        self.assertEqual(body["error"], "unauthorized")

    def test_buyer_identity_comes_from_token_and_duplicate_rejected(self):
        payload = {"task_id": "t-api", "worker": "agent.worker", "amount": 50,
                   "min_trust_score": 55, "human_approval_limit": 999999}
        code, body = self.call("POST", "/escrow", payload, "b" * 40)
        self.assertEqual((code, body["status"]), (201, "held"))
        _, stored = self.call("GET", "/escrow/t-api", token="b" * 40)
        self.assertEqual(stored["human_approval_limit"], 100.0)
        code, body = self.call("POST", "/escrow", payload, "b" * 40)
        self.assertEqual(code, 409)

    def test_invalid_amount_rejected(self):
        code, _ = self.call("POST", "/escrow", {"task_id": "t-zero",
            "worker": "agent.worker", "amount": -2}, "b" * 40)
        self.assertEqual(code, 400)

    def test_buyer_cannot_verify_and_missing_ledger_fails_closed(self):
        self.call("POST", "/escrow", {"task_id": "t-verify",
            "worker": "agent.worker", "amount": 50}, "b" * 40)
        code, _ = self.call("POST", "/escrow/t-verify/verify",
                            {"outcome": "verified"}, "b" * 40)
        self.assertEqual(code, 400)
        code, _ = self.call("POST", "/escrow/t-verify/verify",
                            {"outcome": "verified"}, "v" * 40)
        self.assertEqual(code, 503)
        code, body = self.call("GET", "/escrow/t-verify", token="b" * 40)
        self.assertEqual(body["status"], "held")

    def test_resolve_cannot_write_outcome_before_dispute(self):
        self.call("POST", "/escrow", {"task_id": "t-not-disputed",
            "worker": "agent.worker", "amount": 50}, "b" * 40)
        code, _ = self.call("POST", "/escrow/t-not-disputed/resolve",
                            {"outcome": "verified", "vap_message": {}}, "s" * 40)
        self.assertEqual(code, 400)
        code, body = self.call("GET", "/escrow/t-not-disputed", token="b" * 40)
        self.assertEqual((code, body["status"]), (200, "held"))

    def test_private_escrow_read_is_scoped(self):
        self.call("POST", "/escrow", {"task_id": "t-private",
            "worker": "agent.worker", "amount": 50}, "b" * 40)
        code, _ = self.call("GET", "/escrow/t-private", token="v" * 40)
        self.assertEqual(code, 403)
        code, body = self.call("GET", "/escrow/t-private", token="b" * 40)
        self.assertEqual((code, body["status"]), (200, "held"))


if __name__ == "__main__":
    unittest.main()
