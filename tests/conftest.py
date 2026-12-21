import json
import socket
from pathlib import Path
from typing import Any

import pytest

from money_man.data.database import Database
from money_man.models.money import to_minor

FIXTURE_PATH = Path(__file__).parent / "fixtures" / "balance_sheet.json"


LOCAL_HOSTS = ("127.0.0.1", "::1", "localhost")


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """No test goes online (Yahoo, Eurex...): fetchers are passed in as fakes. A connection
    to another machine fails the test instead of reaching the internet, here and in the CI.
    Allowed: this computer itself (asyncio's event loop on Windows uses it) and a UDP
    "connect", which sends nothing (it only finds the home-network address)."""
    connect, connect_ex = socket.socket.connect, socket.socket.connect_ex

    def allowed(sock: socket.socket, address: Any) -> bool:
        host = address[0] if isinstance(address, tuple) else address
        return sock.type == socket.SOCK_DGRAM or host in LOCAL_HOSTS

    def guarded(original: Any) -> Any:
        def check(sock: socket.socket, address: Any) -> Any:
            if not allowed(sock, address):
                raise RuntimeError(f"A test tried to use the network: {address}")
            return original(sock, address)

        return check

    monkeypatch.setattr(socket.socket, "connect", guarded(connect))
    monkeypatch.setattr(socket.socket, "connect_ex", guarded(connect_ex))


@pytest.fixture(scope="session")
def fixture_data() -> dict[str, Any]:
    return json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))


def load_fixture(database: Database, data: dict[str, Any]) -> None:
    """Insert the synthetic fixture into a migrated database in one transaction."""
    conn = database.connection
    with conn:
        conn.executemany(
            "INSERT INTO accounts(id, name, side, account_type, currency) VALUES (?, ?, ?, ?, ?)",
            [
                (a["id"], a["name"], a["side"], a["account_type"], a["currency"])
                for a in data["accounts"]
            ],
        )
        for snapshot in data["snapshots"]:
            conn.execute(
                "INSERT INTO balance_snapshots(id, snapshot_date, source) VALUES (?, ?, 'fixture')",
                (snapshot["id"], snapshot["snapshot_date"]),
            )
            conn.executemany(
                "INSERT INTO balance_entries(snapshot_id, account_id, amount_minor, source) "
                "VALUES (?, ?, ?, 'fixture')",
                [
                    (snapshot["id"], e["account_id"], to_minor(e["amount"]))
                    for e in snapshot["entries"]
                ],
            )
        conn.executemany(
            "INSERT INTO transfers(id, transfer_date, from_account_id, to_account_id, "
            "amount_minor, note, source) VALUES (?, ?, ?, ?, ?, ?, 'fixture')",
            [
                (
                    t["id"],
                    t["transfer_date"],
                    t["from_account_id"],
                    t["to_account_id"],
                    to_minor(t["amount"]),
                    t.get("note"),
                )
                for t in data["transfers"]
            ],
        )
        conn.executemany(
            "INSERT INTO instruments(id, name, instrument_type) VALUES (?, ?, 'stock')",
            [(i, f"{i} (synthetic)") for i in sorted({p["instrument_id"] for p in data["prices"]})],
        )
        conn.executemany(
            "INSERT INTO prices(instrument_id, price_date, price, source) "
            "VALUES (?, ?, ?, 'fixture')",
            [(p["instrument_id"], p["price_date"], p["price"]) for p in data["prices"]],
        )
        plan = data["equity_plan"]
        conn.executemany(
            "INSERT INTO equity_plan_purchases(id, account_id, instrument_id, plan_year, "
            "purchase_date, quantity, price, restriction_date, outstanding_quantity) "
            "VALUES (?, 'employer-shares', 'EMPLOYER', ?, ?, ?, ?, ?, ?)",
            [
                (
                    p["id"],
                    p["plan_year"],
                    p["purchase_date"],
                    p["quantity"],
                    p["price"],
                    p["restriction_date"],
                    p["outstanding_quantity"],
                )
                for p in plan["purchases"]
            ],
        )
        conn.executemany(
            "INSERT INTO equity_plan_awards(id, account_id, instrument_id, plan_year, kind, "
            "purchase_id, quantity, outstanding_quantity, grant_date, vest_date, status) "
            "VALUES (?, 'employer-shares', 'EMPLOYER', ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    a["id"],
                    a["plan_year"],
                    a["kind"],
                    a["purchase_id"],
                    a["quantity"],
                    a["outstanding_quantity"],
                    a["grant_date"],
                    a["vest_date"],
                    a["status"],
                )
                for a in plan["awards"]
            ],
        )


@pytest.fixture
def loaded_database(tmp_path: Path, fixture_data: dict[str, Any]):
    with Database(tmp_path / "money.sqlite3") as database:
        database.migrate()
        load_fixture(database, fixture_data)
        yield database


@pytest.fixture(autouse=True)
def offline_yahoo(monkeypatch):
    """No test reaches Yahoo Finance: yfinance fails as if offline unless a test passes its
    own fake ``fetch``."""
    import yfinance

    def offline(*args, **kwargs):
        raise ConnectionError("tests run offline")

    monkeypatch.setattr(yfinance, "Ticker", offline)
