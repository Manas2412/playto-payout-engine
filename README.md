# Playto Payout Engine

A minimal payout engine for cross-border payment infrastructure. Merchants accumulate balance from incoming USD payments (credited in paise) and withdraw to Indian bank accounts. The engine handles ledger integrity, concurrency, idempotency, and payout lifecycle.

## Stack

| Layer | Tech |
|-------|------|
| Backend API | Django 4.2 + Django REST Framework |
| Database | PostgreSQL 15 |
| Background jobs | Celery 5 + Redis |
| Frontend | React 18 + Vite + Tailwind CSS |
| Container | Docker + docker-compose |

---

## Quick start (Docker)

```bash
# 1. Clone and copy env
cp .env.example .env

# 2. Start everything
docker-compose up --build

# Frontend: http://localhost:5173
# Backend API: http://localhost:8000/api/v1/
# Django admin: http://localhost:8000/admin/
```

The backend container runs `migrate` + `seed` automatically on start.

---

## Local development (no Docker)

### Prerequisites

- Python 3.11+
- PostgreSQL 15
- Redis 7
- Node 20+

### Backend

```bash
cd backend

python -m venv venv && source venv/bin/activate
pip install -r requirements.txt

# Create a local .env (or export vars)
export DATABASE_URL=postgres://postgres:postgres@localhost:5432/playto_payout
export REDIS_URL=redis://localhost:6379/0
export DJANGO_SETTINGS_MODULE=payout_engine.settings.development

# Create the database
createdb playto_payout

# Run migrations and seed
python manage.py migrate
python manage.py seed

# Start Django dev server
python manage.py runserver

# In a second terminal: Celery worker
celery -A payout_engine worker --loglevel=info

# In a third terminal: Celery beat (scheduled tasks)
celery -A payout_engine beat --loglevel=info
```

### Frontend

```bash
cd frontend
npm install
npm run dev     # http://localhost:5173
```

---

## Running tests

```bash
cd backend
python manage.py test apps.payouts.tests
```

Tests cover:
- **Concurrency**: two simultaneous 60-rupee payout requests against a 100-rupee balance — exactly one succeeds.
- **Idempotency**: same `Idempotency-Key` returns identical response, no duplicate payout.
- **State machine**: illegal transitions are rejected.
- **Ledger invariant**: `sum(credits) − sum(debits) == available_balance` always holds.

---

## API reference

### Merchants

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/api/v1/merchants/` | List all merchants |
| GET | `/api/v1/merchants/{id}/` | Dashboard data (balance, history) |

### Payouts

| Method | Endpoint | Headers | Description |
|--------|----------|---------|-------------|
| POST | `/api/v1/merchants/{id}/payouts/` | `Idempotency-Key: <uuid>` | Create payout |
| GET | `/api/v1/merchants/{id}/payouts/list/` | — | List payouts |
| GET | `/api/v1/merchants/{id}/payouts/{pid}/` | — | Payout detail |
| POST | `/api/v1/payouts/` | `Idempotency-Key`, `X-Merchant-Id` | Spec-compliant global endpoint |

#### Create payout request body

```json
{
  "amount_paise": 50000,
  "bank_account_id": 1
}
```

#### Payout status lifecycle

```
pending → processing → completed
                    → failed (funds returned atomically)
```

---

## Seed data

Three merchants are created with realistic credit histories:

| Merchant | Total Credits |
|----------|---------------|
| Arjun Design Studio | ₹7,450.00 |
| Priya Freelance Tech | ₹8,250.00 |
| Coastal Exports Pvt Ltd | ₹24,800.00 |

---

## Architecture decisions

See [EXPLAINER.md](./EXPLAINER.md) for detailed notes on the ledger model, locking strategy, idempotency implementation, state machine, and an honest AI audit.
