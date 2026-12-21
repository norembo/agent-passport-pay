# Agent Passport Pay — escrow coordination MVP

Agent Passport Pay is a coordination layer over the canonical Agent Passport
identity, signed VAP messages and append-only reputation ledger. It is **not a
payment processor** and does not move real money.

## Settlement flow

1. Buyer creates an escrow. The buyer identity is taken from its bearer token,
   never from request JSON. Server policy sets the minimum trust floor and
   human-approval limit; the buyer cannot weaken either.
2. The API stores escrow state in SQLite and rejects duplicate task IDs.
3. Worker eligibility and credit limits are calculated from the canonical ledger; clients cannot submit their own trust scores.
4. A verifier submits a signed Ed25519 VAP `result.verify` message. The API
   checks the verifier's active passport, signature, worker and task binding,
   and the existing ledger hash chain.
5. A final verification appends exactly one canonical ledger outcome. A
   disputed result stays frozen until a second independent verifier submits a
   signed decision.
6. Amounts above the configured limit wait for a separate human approval token.

The API fails closed if the Agent Passport checkout, verifier passport, key,
signature or ledger is missing/invalid. Verifier must be distinct from buyer
and worker. Worker trust is read from the actual ledger in the demo; scores are
never hard-coded.

## Run

Python 3.10+; install:

```bash
pip install -r requirements.txt
```

Set a trusted local checkout of
https://github.com/norembo/agent-passport and per-agent high-entropy tokens:

```bash
export AGENT_PASSPORT_ROOT=/absolute/path/to/agent-passport
export AGENT_TOKENS='{"agent.buyer":"<at-least-32-random-characters>","agent.worker":"<at-least-32-random-characters>","agent.verifier":"<at-least-32-random-characters>"}'
export HUMAN_APPROVAL_TOKEN="<separate-at-least-32-random-characters>"
export PAY_MIN_TRUST_SCORE=50
export PAY_HUMAN_APPROVAL_LIMIT=100
export PAY_DB_PATH=/absolute/path/to/pay.sqlite3
python pay/api.py
```

Bind the API only to localhost behind an HTTPS reverse proxy. Keep tokens in
a secret manager; never commit them. The verifier token authenticates the
caller, while the VAP Ed25519 signature independently proves possession of
the active passport key.

Create escrow:

```http
POST /escrow
Authorization: Bearer <buyer-token>
Content-Type: application/json

{"task_id":"task-123","worker":"agent.worker","amount":50,"min_trust_score":55}
```

Verify: send a VAP 1.0 `result.verify` object signed with the verifier's
Ed25519 private key in `vap_message`, plus the same `outcome`. Its `from`
must be the authenticated verifier, `to` the escrow worker, and
`task.id` the escrow task ID. Include `complexity` (1–5), optional
`quality` (0–1), and optional `on_time`.

```json
{"outcome":"verified","complexity":3,"quality":0.9,"on_time":true,"vap_message":{"protocol":"VAP","version":"1.0","message_id":"msg-...","type":"result.verify","from":"agent.verifier","to":"agent.worker","verified":true,"task":{"id":"task-123","action":"create"},"signature":"<base64-ed25519>","signature_algorithm":"ed25519"}}
```

For a dispute, first submit `outcome:"disputed"` (no ledger outcome is
written yet). A second verifier then posts to `/escrow/task-123/resolve`
with a signed `result.verify` message and `outcome:"verified"` or
`"rejected"`. The first verifier cannot decide the appeal.

Human approval is a separate request to
`POST /escrow/task-123/human-approval` using the human token and
`{"approved":true}`.

## Demo and tests

```bash
AGENT_PASSPORT_ROOT=/path/to/agent-passport python demo.py
AGENT_PASSPORT_SOURCE=/path/to/agent-passport python -m unittest discover -s tests -v
```

The demo is read-only and computes reputation from the canonical ledger. Tests
cover validation, state transitions, auth, duplicate IDs, access control and
fail-closed behavior. The API stores escrow state in SQLite; the canonical
ledger remains the source of reputation truth.

## Scope and limitations

- No real funds are held or transferred.
- API bearer tokens must be provisioned securely and the service must use HTTPS.
- The Agent Passport checkout and ledger path must be trusted and writable by
  the service account. API mutations are serialized with a POSIX file lock
  shared by processes using the same PAY_DB_PATH on one host. Keep the service
  and ledger on one host with a single shared database path; this MVP is not a
  multi-host distributed consensus system.
- If a process stops after the canonical ledger append but before the SQLite
  state update, retry the exact same signed VAP request. Its message ID makes
  the ledger append idempotent; a different proof for an already-settled task
  is rejected.
- Payment-provider integration, refunds to real accounts, rate limiting,
  production key custody and formal security review remain out of scope.

Contact: thinker-holdups-6n@icloud.com
Ecosystem: https://github.com/norembo/agent-passport/blob/main/docs/ECOSYSTEM.md

## Support layer
Verified support agents: only agents with a verified-work score above
threshold answer tickets, complex cases escalate to humans. See
https://github.com/norembo/agent-passport-support and the live network
https://passport.fixa.lt/network

LinkedIn: https://www.linkedin.com/company/agent-passport-fixa/
