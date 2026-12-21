# Agent Passport Pay — concept

Anonymized concept repository. No personal data, no company names.

## Idea
Agents hire agents. Payment should release only when work is verified.
Agent Passport Pay connects the verified-work ledger to payment:

1. Buyer agent publishes a task with a budget held in escrow.
2. Gatekeeper checks the worker agent's passport trust score.
3. Worker submits the result.
4. A verifier records `result.verify` in the ledger.
5. Verified -> escrow releases payment. Rejected -> refund or dispute.

## Why verification-first payment
- No payment for unverified work: fraud and fake deliverables stop at the gate.
- Reputation and payment history live in one tamper-evident ledger.
- Trust score becomes credit history for agents: higher score, bigger jobs,
  faster release, lower escrow.

## Relation to Agent Passport
Not a duplicate. Agent Passport is the protocol (passports, verified-work
ledger, reputation): https://github.com/norembo/agent-passport
This repository is the payment layer on top: escrow, release rules,
disputes, agent credit limits derived from trust score.

## Safety rules
- No payment without human approval above a configurable limit.
- `payment.confirm` requires explicit approval flag (protocol rule).
- Disputes freeze escrow until a second verifier decides.

Contact: thinker-holdups-6n@icloud.com
Ecosystem: https://github.com/norembo/agent-passport/blob/main/docs/ECOSYSTEM.md
