# MiniFIX — FIX 4.4 Electronic Trading Simulator

MiniFIX is a miniature electronic trading system simulating FIX Protocol 4.4 communication between an institutional trading client (**FIX Initiator**) and an exchange simulator (**FIX Acceptor**) backed by **QuickFIX** and **PostgreSQL**.

## Architecture

```
+-------------------+      FIX 4.4 / TCP      +----------------------+
|  Trading Client   | <=====================> |  Exchange Simulator  |
|  (FIX Initiator)  |   Logon, D, F, 8, 9     |    (FIX Acceptor)    |
+---------+---------+                         +----------+-----------+
          |                                              |
          +------------------+     +---------------------+
                             |     |
                             v     v
                      +------+-----+------+
                      |    PostgreSQL     |
                      |  orders           |
                      |  executions       |
                      |  fix_messages     |
                      |  sessions         |
                      |  order_state_     |
                      |    transitions    |
                      |  client_commands  |
                      +---------+---------+
                                ^
                                |
                         +------+------+
                         |   cli.py    |
                         +-------------+
```

### Components

1. **Exchange Simulator (`exchange/acceptor.py`, `minifix/exchange/acceptor_app.py`)**
   - Real QuickFIX `SocketAcceptor` (`EXCHANGE` <-> `CLIENT_A`, FIX 4.4).
   - Validates incoming `NewOrderSingle` (`35=D`) and `OrderCancelRequest` (`35=F`) against `config/FIX44.xml`.
   - Delegates business logic to `ExchangeExecutionEngine` (`minifix/domain/execution_engine.py`): deterministic liquidity-aware fills, partial fills, passive limit resting, rejections, and cancellations.
   - Emits `ExecutionReport` (`35=8`) and `OrderCancelReject` (`35=9`) messages.

2. **Trading Client (`client/initiator.py`, `minifix/client/initiator_app.py`)**
   - Real QuickFIX `SocketInitiator` with automatic reconnection and persistent sequence numbers (`ResetOnLogon=N`).
   - Maintains client-side order state (`NEW -> PENDING_NEW -> NEW/REJECTED -> PARTIALLY_FILLED -> FILLED`, `PENDING_CANCEL -> CANCELED`).
   - Polls `client_commands` in PostgreSQL so `cli.py` can submit and cancel orders while the initiator runs.

3. **PostgreSQL Persistence (`minifix/db/`)**
   - SQLAlchemy 2.0 models: `Order`, `Execution`, `FixMessage`, `FixSession`, `OrderStateTransition`, `ClientCommand`.
   - Unique constraints `(role, cl_ord_id)` and `(role, exec_id)` enforce idempotency and prevent duplicate orders or duplicate executions.

## Setup (Local)

### Prerequisites
- Python 3.11+
- PostgreSQL 14+
- C++ compiler (`clang++` or `g++`) for building `quickfix`

### Installation

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env
# Edit .env if your PostgreSQL user/database differs

createdb minifix
createdb minifix_test

python cli.py init-db
```

## Running the System

Open three terminals (with `.venv` activated):

**Terminal 1 — Start the Exchange Simulator:**
```bash
python -m exchange.acceptor
```

**Terminal 2 — Start the Trading Client:**
```bash
python -m client.initiator
```

**Terminal 3 — Submit & Inspect Orders via CLI:**
```bash
# Submit a marketable limit order (fills immediately)
python cli.py submit --symbol RELIANCE --side BUY --qty 100 --type LIMIT --price 1250

# Submit a passive limit order (rests on book as NEW) and cancel it
python cli.py submit --symbol RELIANCE --side BUY --qty 50 --type LIMIT --price 1200 --cl-ord-id ORD123
python cli.py cancel --order-id ORD123

# Inspect persisted state
python cli.py orders
python cli.py executions
python cli.py sessions
python cli.py messages
```

## Running with Docker Compose

```bash
docker compose up --build -d
docker compose exec client python cli.py submit --symbol RELIANCE --side BUY --qty 100 --type LIMIT --price 1250
docker compose exec client python cli.py orders
docker compose exec client python cli.py executions
docker compose exec client python cli.py sessions
```

## Running Tests

Ensure `minifix_test` database exists and `TEST_DATABASE_URL` in `.env` points to it:

```bash
pytest
```

## Example FIX 4.4 Message Flow

1. **Logon (`35=A`)**:
   `8=FIX.4.4|9=70|35=A|34=1|49=CLIENT_A|52=...|56=EXCHANGE|98=0|108=30|10=...|`
2. **NewOrderSingle (`35=D`)**:
   `8=FIX.4.4|9=...|35=D|34=2|49=CLIENT_A|56=EXCHANGE|11=ORD-...|21=1|38=100|40=2|44=1250|54=1|55=RELIANCE|59=0|60=...|10=...|`
3. **ExecutionReport — Accepted (`35=8`, `150=0`, `39=0`)**:
   `8=FIX.4.4|...|35=8|...|17=EXEC-...|37=EX-...|11=ORD-...|150=0|39=0|55=RELIANCE|54=1|38=100|151=100|14=0|6=0|10=...|`
4. **ExecutionReport — Filled (`35=8`, `150=F`, `39=2`)**:
   `8=FIX.4.4|...|35=8|...|17=EXEC-...|37=EX-...|11=ORD-...|150=F|39=2|55=RELIANCE|54=1|38=100|32=100|31=1250|151=0|14=100|6=1250|10=...|`
5. **OrderCancelRequest (`35=F`)** & **ExecutionReport — Canceled (`35=8`, `150=4`, `39=4`)** for resting/partially-filled orders.

## Troubleshooting

- **QuickFIX `FieldNotFound` or `UnsupportedMessageType`**: Ensure `config/FIX44.xml` is present and `DataDictionary` in `config/*.cfg` points to it.
- **Sequence number mismatch (`MsgSeqNum too low`)**: Both `initiator.cfg` and `acceptor.cfg` use `ResetOnLogon=N` with persistent `FileStorePath`. If you wipe one side's `var/fix_store/` directory, wipe the other side's as well (or set `ResetOnLogon=Y` for a clean reset).
- **PostgreSQL connection error**: Verify PostgreSQL is running (`pg_isready`) and `DATABASE_URL` / `TEST_DATABASE_URL` in `.env` match your local role.
