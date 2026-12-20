import json, os, sys, threading, unittest, urllib.request
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(__file__)), "pay"))
from http.server import HTTPServer
import api

class ApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = HTTPServer(("127.0.0.1", 0), api.Handler)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
    def call(self, method, path, data=None):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", method=method,
            data=json.dumps(data).encode() if data else None,
            headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req) as r:
            return r.status, json.loads(r.read())
    def test_flow(self):
        code, body = self.call("POST", "/escrow", {"task_id": "t-api", "buyer": "agent.jonas",
                                                   "worker": "agent.muse", "amount": 50})
        self.assertEqual((code, body["status"]), (201, "held"))
        code, body = self.call("POST", "/escrow/t-api/verify",
                               {"verifier": "agent.chatgpt", "outcome": "verified"})
        self.assertEqual(body["status"], "released")
        code, body = self.call("GET", "/credit/agent.hermes?score=78.7&verified_tasks=7")
        self.assertGreater(body["credit_limit"], 0)

if __name__ == "__main__":
    unittest.main()
