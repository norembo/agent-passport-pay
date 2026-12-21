"""Integration tests against an isolated copy of the canonical Agent Passport code."""
import json
import os
import shutil
import tempfile
import unittest
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path
from http.server import HTTPServer

PAY_DIR = Path(__file__).resolve().parents[1] / "pay"
sys.path.insert(0, str(PAY_DIR))

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from escrow import Escrow
from ledger_adapter import append_verified_result, read_agent_trust
import api
import ledger_adapter


class LedgerIntegrationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source = os.environ.get("AGENT_PASSPORT_SOURCE")
        if not source:
            raise RuntimeError("AGENT_PASSPORT_SOURCE must point to a canonical Agent Passport checkout")
        cls.temp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temp.name) / "agent-passport"
        (cls.root / "passport").mkdir(parents=True)
        (cls.root / "sdk" / "python").mkdir(parents=True)
        shutil.copy2(Path(source) / "passport" / "passport.py", cls.root / "passport" / "passport.py")
        shutil.copy2(Path(source) / "sdk" / "python" / "vap.py", cls.root / "sdk" / "python" / "vap.py")
        (cls.root / "registry" / "passports").mkdir(parents=True)
        cls.old_root = os.environ.get("AGENT_PASSPORT_ROOT")
        cls.old_tokens = os.environ.get("AGENT_TOKENS")
        cls.old_human = os.environ.get("HUMAN_APPROVAL_TOKEN")
        os.environ["AGENT_PASSPORT_ROOT"] = str(cls.root)
        os.environ["AGENT_TOKENS"] = json.dumps({
            "agent.buyer": "b" * 40, "agent.verifier": "v" * 40
        })
        os.environ["HUMAN_APPROVAL_TOKEN"] = "h" * 40
        api.read_agent_trust = ledger_adapter.read_agent_trust
        api.DB_PATH = str(Path(cls.temp.name) / "pay.sqlite3")
        cls.server = HTTPServer(("127.0.0.1", 0), api.Handler)
        cls.port = cls.server.server_address[1]
        cls.server_thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.server_thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        if cls.old_root is None:
            os.environ.pop("AGENT_PASSPORT_ROOT", None)
        else:
            os.environ["AGENT_PASSPORT_ROOT"] = cls.old_root
        if cls.old_tokens is None:
            os.environ.pop("AGENT_TOKENS", None)
        else:
            os.environ["AGENT_TOKENS"] = cls.old_tokens
        if cls.old_human is None:
            os.environ.pop("HUMAN_APPROVAL_TOKEN", None)
        else:
            os.environ["HUMAN_APPROVAL_TOKEN"] = cls.old_human
        cls.temp.cleanup()

    def setUp(self):
        from importlib.util import spec_from_file_location, module_from_spec
        spec = spec_from_file_location("test_passport_core", self.root / "passport" / "passport.py")
        self.passport = module_from_spec(spec)
        spec.loader.exec_module(self.passport)
        spec = spec_from_file_location("test_vap_sdk", self.root / "sdk" / "python" / "vap.py")
        self.vap = module_from_spec(spec)
        spec.loader.exec_module(self.vap)

        self.verifier_key = Ed25519PrivateKey.generate()
        self.worker_key = Ed25519PrivateKey.generate()
        self.verifier_private_pem = self.verifier_key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption()).decode()
        verifier_public_pem = self.verifier_key.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()
        worker_public_pem = self.worker_key.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()

        verifier = self.passport.create_passport(
            "agent.verifier", "Integration verifier", "test", ["verification"],
            public_key=verifier_public_pem, key_algorithm="ed25519", trust_level="trusted")
        worker = self.passport.create_passport(
            "agent.worker", "Integration worker", "test", ["python"],
            public_key=worker_public_pem, key_algorithm="ed25519")
        self._write_passport(verifier)
        self._write_passport(worker)
        self.ledger_path = self.root / "registry" / "ledger.jsonl"
        seed = self.passport.Ledger.genesis()
        for i in range(3):
            seed.append_outcome(task_id=f"seed-{i}", worker="agent.verifier",
                                verifier="agent.worker", action="seed",
                                outcome="verified", complexity=5, quality=1.0)
        self.ledger_path.write_text(seed.to_jsonl(), encoding="utf-8")
        self.escrow = Escrow("integration-task-001", "agent.buyer", "agent.worker", 25)

    def api_call(self, method, path, data=None, token=None):
        raw = json.dumps(data).encode() if data is not None else None
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = "Bearer " + token
        request = urllib.request.Request(
            "http://127.0.0.1:{0}{1}".format(self.port, path),
            method=method, data=raw, headers=headers)
        try:
            with urllib.request.urlopen(request) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read())

    def _write_passport(self, passport):
        path = self.root / "registry" / "passports" / (passport["agent_id"] + ".json")
        path.write_text(json.dumps(passport), encoding="utf-8")

    def _signed_message(self, task_id="integration-task-001", worker="agent.worker", verified=True):
        msg = self.vap.make("result.verify", "agent.verifier", worker,
                            task={"id": task_id, "action": "integration-test"},
                            verified=verified)
        return self.vap.sign_ed25519(msg, self.verifier_private_pem)

    def test_http_api_creates_escrow_verifies_vap_and_releases(self):
        code, body = self.api_call("POST", "/escrow",
            {"task_id": "api-ledger-task", "worker": "agent.worker", "amount": 25},
            "b" * 40)
        self.assertEqual((code, body["status"]), (201, "held"))
        msg = self._signed_message(task_id="api-ledger-task")
        code, body = self.api_call("POST", "/escrow/api-ledger-task/verify",
            {"outcome": "verified", "vap_message": msg,
             "complexity": 3, "quality": 0.9, "on_time": True}, "v" * 40)
        self.assertEqual((code, body["status"]), (200, "released"))
        code, body = self.api_call("GET", "/escrow/api-ledger-task", token="b" * 40)
        self.assertEqual((code, body["status"]), (200, "released"))
        ledger = self.passport.Ledger.from_jsonl(self.ledger_path.read_text(encoding="utf-8"))
        self.assertEqual(ledger.verify_chain(), [])
        self.assertEqual(ledger.entries[-1]["task_id"], "api-ledger-task")
        self.assertEqual(read_agent_trust("agent.worker")["verified_tasks"], 1)

    def test_http_api_rejects_tampered_signature_without_releasing(self):
        code, _ = self.api_call("POST", "/escrow",
            {"task_id": "api-bad-signature", "worker": "agent.worker", "amount": 25},
            "b" * 40)
        self.assertEqual(code, 201)
        msg = self._signed_message(task_id="api-bad-signature")
        msg["task"]["action"] = "tampered"
        code, _ = self.api_call("POST", "/escrow/api-bad-signature/verify",
            {"outcome": "verified", "vap_message": msg}, "v" * 40)
        self.assertEqual(code, 400)
        code, body = self.api_call("GET", "/escrow/api-bad-signature", token="b" * 40)
        self.assertEqual((code, body["status"]), (200, "held"))
        ledger = self.passport.Ledger.from_jsonl(self.ledger_path.read_text(encoding="utf-8"))
        self.assertEqual(len(ledger.entries), 4)

    def test_dispute_requires_signed_vap_and_does_not_write_ledger(self):
        code, _ = self.api_call("POST", "/escrow",
            {"task_id": "api-dispute-proof", "worker": "agent.worker", "amount": 25},
            "b" * 40)
        self.assertEqual(code, 201)
        code, _ = self.api_call("POST", "/escrow/api-dispute-proof/verify",
            {"outcome": "disputed"}, "v" * 40)
        self.assertEqual(code, 400)
        code, body = self.api_call("POST", "/escrow/api-dispute-proof/verify",
            {"outcome": "disputed",
             "vap_message": self._signed_message(
                 task_id="api-dispute-proof", verified=False)}, "v" * 40)
        self.assertEqual((code, body["status"]), (200, "disputed"))
        ledger = self.passport.Ledger.from_jsonl(
            self.ledger_path.read_text(encoding="utf-8"))
        self.assertEqual(len(ledger.entries), 4)  # genesis only; no outcome before resolution

    def test_signed_result_appends_canonical_ledger_and_updates_reputation(self):
        msg = self._signed_message()
        entry = append_verified_result(self.escrow, "agent.verifier",
            {"vap_message": msg, "complexity": 3, "quality": 0.95, "on_time": True}, "verified")
        self.assertEqual(entry["type"], "task_outcome")
        self.assertEqual(entry["worker"], "agent.worker")
        self.assertEqual(entry["verifier"], "agent.verifier")
        self.assertEqual(entry["evidence"]["vap_message_id"], msg["message_id"])

        ledger = self.passport.Ledger.from_jsonl(self.ledger_path.read_text(encoding="utf-8"))
        self.assertEqual(ledger.verify_chain(), [])
        self.assertEqual(len(ledger.entries), 5)
        trust = read_agent_trust("agent.worker")
        self.assertEqual(trust["verified_tasks"], 1)
        self.assertGreater(trust["score"], 50)

    def test_same_signed_message_is_idempotent_but_new_message_replay_is_rejected(self):
        msg = self._signed_message()
        data = {"vap_message": msg, "complexity": 2}
        first = append_verified_result(self.escrow, "agent.verifier", data, "verified")
        second = append_verified_result(self.escrow, "agent.verifier", data, "verified")
        self.assertEqual(first["entry_id"], second["entry_id"])
        replay = self._signed_message()
        with self.assertRaisesRegex(ValueError, "already has a ledger outcome"):
            append_verified_result(self.escrow, "agent.verifier",
                                   {"vap_message": replay}, "verified")

    def test_invalid_signature_is_rejected_without_ledger_write(self):
        msg = self._signed_message()
        msg["task"]["action"] = "tampered-after-signing"
        with self.assertRaisesRegex(ValueError, "invalid Ed25519 VAP signature"):
            append_verified_result(self.escrow, "agent.verifier",
                                   {"vap_message": msg}, "verified")
        ledger = self.passport.Ledger.from_jsonl(self.ledger_path.read_text(encoding="utf-8"))
        self.assertEqual(len(ledger.entries), 4)
        self.assertEqual(ledger.verify_chain(), [])

    def test_wrong_task_or_worker_binding_is_rejected(self):
        for msg in (self._signed_message(task_id="other-task"),
                    self._signed_message(worker="agent.other")):
            with self.subTest(message=msg["task"]["id"], worker=msg["to"]):
                with self.assertRaisesRegex(ValueError, "does not match escrow"):
                    append_verified_result(self.escrow, "agent.verifier",
                                           {"vap_message": msg}, "verified")

    def test_inactive_worker_passport_is_rejected(self):
        worker_path = self.root / "registry" / "passports" / "agent.worker.json"
        worker = json.loads(worker_path.read_text(encoding="utf-8"))
        worker["status"] = "suspended"
        worker_path.write_text(json.dumps(worker), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "worker passport is not active"):
            append_verified_result(self.escrow, "agent.verifier",
                                   {"vap_message": self._signed_message()}, "verified")
        ledger = self.passport.Ledger.from_jsonl(self.ledger_path.read_text(encoding="utf-8"))
        self.assertEqual(len(ledger.entries), 4)

    def test_tampered_ledger_fails_closed(self):
        msg = self._signed_message()
        append_verified_result(self.escrow, "agent.verifier",
                               {"vap_message": msg}, "verified")
        lines = self.ledger_path.read_text(encoding="utf-8").splitlines()
        row = json.loads(lines[-1])
        row["quality"] = 0.01
        lines[-1] = json.dumps(row)
        self.ledger_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        with self.assertRaisesRegex(RuntimeError, "ledger chain invalid"):
            read_agent_trust("agent.worker")


if __name__ == "__main__":
    unittest.main()
