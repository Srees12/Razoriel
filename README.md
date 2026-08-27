# Razoriel

**AI Agents That Don't Just Recommend. They Transact.**

Razoriel is an experimental AI-native commerce platform where autonomous agents understand a
customer's intent, discover products, negotiate with merchant agents inside hard boundaries,
assess transaction risk, enforce deterministic financial policy, execute a payment against
Razorpay's **test/sandbox** infrastructure, recover from failures and leave a complete audit trail.

> Razoriel is an independent project built for the Razorpay Buildathon 2026. It is **not** an
> official Razorpay product and is not affiliated with Razorpay. It never uses live credentials.

## Problem

An LLM can tell you what to buy. It cannot be trusted to move money. Giving an agent direct access
to a payment API means a hallucinated price, a prompt injection or a retry loop turns into a real
debit. Agentic commerce therefore needs a boundary between *intelligence* and *authority*.

## Vision

Razoriel separates the two:

```
AI PROPOSES -> POLICY VALIDATES -> RISK CHECKS -> AUTHORIZATION -> EXECUTION -> AUDIT
```

The LLM handles intent understanding, negotiation language, explanation and recovery
recommendations. Deterministic code owns math, thresholds, state transitions, policy decisions and
anything that can cause money to move.

## Architecture

```mermaid
flowchart TD
    U[User] --> FE[Next.js frontend]
    FE --> API[FastAPI]
    API --> ORCH[Transaction orchestrator]
    ORCH --> BA[Buyer Agent]
    ORCH --> MA[Merchant Agent]
    BA <--> NEG[Negotiation engine]
    MA <--> NEG
    NEG --> RISK[Risk engine]
    RISK --> POL[Policy engine]
    POL --> PAY[Payment service]
    PAY --> RZP[(Razorpay test / sandbox)]
    ORCH --> AUDIT[(Agent event log)]
    ORCH --> DB[(PostgreSQL)]
```

## Project status

Razoriel is built in phases. **Phases 1-11 are complete.**

| Phase | Scope | Status |
| --- | --- | --- |
| 1 | Monorepo, FastAPI, Next.js, PostgreSQL, Docker, configuration | Done |
| 2 | Database models, migrations, synthetic seed data | Done |
| 3 | Product discovery (structured search API) | Done |
| 4 | Buyer Agent (intent extraction) | Done |
| 5 | Merchant Agent (quoting within merchant limits) | Done |
| 6 | Negotiation engine (bounded rounds, persisted transcript) | Done |
| 7 | Risk engine (weighted deterministic scoring) | Done |
| 8 | Policy engine (authorization rules, approval band) | Done |
| 9 | Transaction orchestrator (persisted state machine, human approval) | Done |
| 10 | Payment service (idempotent execution, orders, retries) | Done |
| 11 | Razorpay TEST integration (order, Checkout callback, capture) | Done |
| 12-13 | Failure recovery, audit trail | Planned |
| 14-16 | Frontend dashboards, demo mode, evaluation | Planned |
| 17-20 | Security, testing, polish, deployment docs | Planned |

## Repository layout

```
backend/     FastAPI service (app/api, app/core, app/db, app/models, app/schemas, app/services)
  migrations/  Alembic revisions
  scripts/     seed.py — synthetic dataset generator
frontend/    Next.js App Router frontend (TypeScript, Tailwind CSS)
docker-compose.yml
.env.example
```

## Database

PostgreSQL, accessed through SQLAlchemy 2.0 with Alembic migrations. Tables: `users`,
`customers`, `merchants`, `products`, `transactions`, `negotiations`, `risk_assessments`,
`payments`, `orders`, `agent_events`, `policies`.

Two design decisions matter for the rest of the system:

- **All money is stored as integer paise** (`app/core/money.py`). No float ever touches an amount,
  and Razorpay's API expects paise anyway.
- **Negotiation and policy limits live in data, not in code.** A merchant's
  `min_acceptable_price` / `max_discount_percent` and the `policies` table are what the engines
  read, so the LLM is never the thing enforcing a boundary.

Migrations run automatically when the backend container starts. Manually:

```bash
cd backend
alembic upgrade head
alembic revision --autogenerate -m "describe change"
```

### Synthetic data

```bash
cd backend
python -m scripts.seed --scale small     # 8 merchants / 60 products / 50 customers / 300 txns
python -m scripts.seed --reset           # full: 20 / 500 / 1,000 / 10,000
```

The generator is deterministic (fixed RNG seed) and every transaction it writes is flagged
`is_synthetic = true`. It includes normal purchases, high-value purchases, failed payments and
recoveries, blocked high-risk transactions, negotiations, refunds and repeat customers, plus the
fixed products the scripted demo depends on (`Velocity Runner X` at ₹4,800 with a ₹4,500 floor).
**This is synthetic data — it is not Razorpay production data.**

## Product discovery API

```
GET /api/products?category=running%20shoes&size=8&max_price=500000&limit=5
GET /api/products/categories
GET /api/products/{id}
```

`max_price` / `min_price` are paise. Search is deterministic: filtering is SQL over validated
fields (`ProductQuery`), and ranking is a fixed weighted score over budget fit, product rating,
delivery speed and merchant trust — the same query always returns the same rows in the same order.
An agent may later *propose* the query fields, but no free-form text ever reaches the database.
Out-of-stock products and offline merchants are excluded by default, and `min_acceptable_price`
(the negotiation floor) is never included in a discovery response.

## Buyer Agent

```
POST /api/buyer/parse    {"text": "I need running shoes, size 8, under ₹5,000."}
POST /api/buyer/intent   → the same intent, plus discovery results
```

The agent converts a sentence into a `PurchaseIntent`: category, keywords, budget in paise,
size, quantity, delivery deadline, a computed confidence and any `missing_fields`. That schema is
the agent's entire output surface — it has no payee, no payment method and no approval flag, so
an instruction embedded in the customer's text has nothing to act on. Requests are capped at 500
characters and stripped of control characters, and a budget above ₹10,00,000 is refused rather
than inferred.

Parsing is deterministic today and the response says so (`parser: "rule_based"`). When an LLM
provider is configured it may propose the same fields and the label changes to `llm_assisted`;
Razoriel never presents rule-based output as model output. A request with no recognisable
category returns a clarifying question instead of guessing.

## Merchant Agent

```
POST /api/merchant/quote  {"product_id": "...", "offered_unit_price": 400000, "round_number": 1}
```

A quote is arithmetic, not judgement. Two numbers bound it — the product's
`min_acceptable_price` and the merchant's `max_discount_percent` — and the binding floor is
whichever is higher. Offers at or above the merchant's `auto_accept_discount_percent` band are
accepted outright; below it the merchant counters, conceding 50% / 80% / 100% of the list-to-floor
gap on rounds 1, 2 and 3 and marking the quote final once it reaches the floor. Later rounds
unlock nothing further.

The floor is computed in `app/services/merchant.py`, used there, and never serialised: the `Quote`
schema has no floor, no discount cap and no headroom field, so a buyer — or a model acting for
one — cannot negotiate against a number it never receives. Accepting never charges more than the
buyer offered, and never more than list price.

## Negotiation engine

```
POST /api/negotiation/run  {"product_id": "...", "budget_max": 500000, "transaction_id": null}
```

The loop is the safety property. It runs at most `max_negotiation_rounds` — a row in the
`policies` table, read at request time — and a permissive value cannot make it unbounded, because
the engine also clamps to `ABSOLUTE_MAX_ROUNDS`. The buyer opens at 88% of its ceiling and
concedes 0% / 50% / 85% of the remaining gap, never offers above its budget, and never bids past
a counter already on the table. The merchant's floor is enforced on its own side, so an agreement
is by construction between the two limits; anything outside them ends as `BUDGET_EXCEEDED` rather
than being rounded into acceptability.

With a `transaction_id`, every round is written to `negotiations` as two rows — what was asked,
what was answered — so the transcript survives a restart. Agreeing a price is not permission to
pay it: that decision belongs to the risk and policy engines.

## Risk engine

```
POST /api/risk/assess  {"customer_id": "...", "amount": 600000, "merchant_id": null}
```

Six signals, each read from the database and normalised to 0-1, each multiplied by a fixed
weight that sums to one: how far the amount sits outside the customer's average spend (0.30),
the amount against the `high_value_limit` policy (0.15), account age (0.15), past payment
failures (0.15), merchant verification and rating (0.15), and transactions in the last 24 hours
(0.10). The score is the sum, and the response carries every feature's value, weight and
contribution, so a decision can be re-derived by hand.

The `LOW` / `MEDIUM` / `HIGH` cut-offs come from the `risk_thresholds` policy row, so tightening
the system is a data change rather than a deploy. Absent history scores 0.5 rather than 0 —
not knowing a customer is not evidence they are safe. No model participates: an LLM may later
narrate a score, but it cannot produce or alter one, and `HIGH` is a fact for the policy engine
and orchestrator to act on, not an action this engine takes.

## Policy engine

```
POST /api/policy/evaluate  {"customer_id": "...", "amount": 900000, "merchant_id": null}
→ AUTONOMOUS_PAYMENT_ALLOWED | HUMAN_APPROVAL_REQUIRED | TRANSACTION_BLOCKED
```

This is the only component that says whether money may move. Seven rules are evaluated, each a
comparison against a `policies` row or a database fact — supported currency, the high-value
ceiling, a `HIGH` risk score, a `MEDIUM` risk score, the autonomous limit, merchant verification,
merchant availability — and the verdict is the most restrictive rule that fired. All seven are
returned with their individual verdicts, so an escalation can be explained without guesswork.

Two properties make the verdict hard to talk around. The caller cannot supply a risk score: the
engine runs the assessment itself, so nothing upstream can lower the bar by describing the
transaction favourably. And `autonomous_limit` is clamped to `ABSOLUTE_AUTONOMOUS_CEILING` — a
policy row can tighten autonomy, never widen it beyond what the code permits, so a bad or hostile
configuration change cannot hand an agent unlimited spending authority.

A verdict is a permission, not an action; the payment service in Phase 10 is what reads it.

## Transaction orchestrator

```
POST /api/transactions                      {"customer_id": "...", "text": "I need running shoes size 8 under ₹5,000"}
GET  /api/transactions                      recent transactions
GET  /api/transactions/{id}                 state plus its audit trail
POST /api/transactions/{id}/decision        {"approved": true, "approver": "ops"}
```

One request drives the whole chain and every step is written down before the next one starts:

```
CREATED → PARSING → DISCOVERING → NEGOTIATING → RISK_ASSESSMENT → POLICY_VALIDATION
        → APPROVED | AWAITING_APPROVAL | BLOCKED
```

Status changes only go through `transition()`, which refuses any move not declared in `TRANSITIONS`
and records an `agent_events` row as it goes. That is what stops a step being skipped: nothing can
reach `APPROVED` without passing through policy validation, and the terminal states (`REJECTED`,
`BLOCKED`, `CANCELLED`, `COMPLETED`) have no outgoing edges, so a blocked transaction cannot be
revived by a later approval. A human decision is accepted only from `AWAITING_APPROVAL`; anything
else is a `409`.

The orchestrator does not pay; Phase 10's payment service is what walks the payment-side
transitions. Events store structured facts and short summaries — amounts, categories, decisions,
reasons — never model reasoning.

## Payment service

```
POST /api/transactions/{id}/pay       {}  → 200 paid, or 409 if the state does not authorize it
GET  /api/transactions/{id}/payments  every attempt, in order
```

This is the only code that moves money, and the interesting part is what the request cannot say.
`PaymentRequest` has two fields — an optional idempotency key and a demo-only failure switch. There
is no amount, no payee, no currency, no approval flag:

```python
amount = transaction.negotiated_amount   # what the negotiation actually agreed
if transaction.policy_decision is None or blocked or transaction.approval_required:
    raise PaymentNotAllowed(...)
if transaction.status not in {APPROVED, FAILED}:
    raise PaymentNotAllowed(...)
```

Authorization is a precondition rather than an argument, so the worst a caller (or a compromised
agent) can do is ask for a payment policy already permitted, at the amount already agreed.

Each attempt is written to `payments` before the gateway is called, keyed by a unique
`idempotency_key`. A replayed key returns the original attempt rather than charging again — and the
replay check runs *before* the state guard, because a successful first call leaves the transaction
in exactly the state that would reject the retry. The attempt budget is `1 + max_payment_retries`
from the `policies` table, clamped by `ABSOLUTE_MAX_RETRIES` so a config row cannot grant unlimited
retries. A success writes an `orders` row and finishes at `COMPLETED`; a failure lands on `FAILED`,
which is payable again until the budget runs out.

Payments run through `LOCAL_SIMULATION` while Razorpay test keys are absent, and every simulated
identifier is prefixed `sim_` so nothing in the database or the UI can pass for a real Razorpay
payment.

## Razorpay TEST mode

Setting `RAZORPAY_KEY_ID` and `RAZORPAY_KEY_SECRET` (test keys only, `rzp_test_…`) switches
`payment_mode` to `RAZORPAY_TEST` and swaps the simulator for a gateway that talks to
`api.razorpay.com/v1`. The shape of a payment changes with it, because a real card payment is not
synchronous:

```
POST /api/transactions/{id}/pay      → creates a Razorpay order, transaction sits at PAYMENT_PENDING
                                       response is awaiting_checkout with the public key id
customer completes Razorpay Checkout
POST /api/transactions/{id}/pay/confirm → verify signature → fetch payment → capture → PAID → COMPLETED
```

Creating an order is not payment, so the API never reports `paid` until a callback has survived
four checks: the HMAC-SHA256 signature over `order_id|payment_id` compared with
`hmac.compare_digest`, the order the payment belongs to, the amount against the persisted
`negotiated_amount`, and the currency. The browser's claim about payment status is ignored — state
is re-read from Razorpay, and an `authorized` payment is captured before anything is marked paid.
A callback that fails a check is audited as `payment_callback_rejected` and returns `409` without
consuming the attempt, so a forged callback cannot fail a payment the real customer is still
making.

`GET /api/payments/config` returns the mode and the **public** key id for Checkout. The key secret
never leaves the backend: it is used for HTTP Basic auth and signature verification only, and is
never logged, audited, sent to an LLM, or served to the browser. The `simulate_failure` demo
control is honoured only by the simulator, so no demo switch can fabricate a Razorpay outcome.

## Installation

Requirements: Docker with Compose v2. For local (non-Docker) development, Python 3.11+ and
Node.js 20+.

```bash
git clone <this-repo>
cd razoriel
cp .env.example .env
```

## Environment setup

All secrets live in `.env`, which is git-ignored. `.env.example` documents every variable:

| Variable | Purpose |
| --- | --- |
| `DATABASE_URL` | PostgreSQL connection string |
| `LLM_PROVIDER` / `LLM_API_KEY` / `LLM_MODEL` | Agent reasoning provider (`none` disables LLM calls) |
| `RAZORPAY_KEY_ID` / `RAZORPAY_KEY_SECRET` | Razorpay **test** credentials, backend-only |
| `DEMO_MODE` | Enables the deterministic demo scenarios |
| `NEXT_PUBLIC_API_BASE_URL` | Browser-visible backend URL (no secrets) |

`RAZORPAY_KEY_SECRET` and `LLM_API_KEY` are never exposed to the frontend and are never sent to an
LLM. When Razorpay credentials are absent the API reports `payment_mode = LOCAL_SIMULATION` and the
UI labels it as such; it never presents a simulation as a real Razorpay payment.

## Running locally

```bash
docker compose up --build
```

- Frontend: http://localhost:3000
- API docs: http://localhost:8000/docs
- Health:   http://localhost:8000/api/health

Without Docker:

```bash
# backend
cd backend
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
uvicorn app.main:app --reload

# frontend
cd frontend
npm install
npm run dev
```

## Testing

```bash
cd backend && pytest && ruff check . && mypy app
cd frontend && npm run lint && npm run typecheck
```

## Limitations

- Test/sandbox payments only; live Razorpay credentials are out of scope by design.
- Agent behaviour, negotiation, risk and policy engines arrive in later phases.
- All catalogue and transaction data is clearly labelled **synthetic data**.

## Future improvements

Bounded multi-round negotiation, ML-assisted risk scoring, evaluation harness with measured
accuracy/latency metrics, and a live agent-activity view backed by server-sent events.
