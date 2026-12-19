from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from demo.refunds import CommandConflict, RefundLedger, evaluate_refund
from demo.server import app


@pytest.fixture
def ledger(tmp_path):
    return RefundLedger(tmp_path / "refunds.sqlite3")


def test_concurrent_command_is_atomic_and_survives_reopen(ledger):
    def commit_same_command(_):
        return ledger.commit("command", "operation", 13_750, "USD")

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(commit_same_command, range(8)))

    assert len({payment.receipt for payment, _ in results}) == 1
    assert sum(created for _, created in results) == 1
    reopened = RefundLedger(ledger.path)
    assert len(reopened.payments_for("operation")) == 1
    with pytest.raises(CommandConflict):
        reopened.commit("command", "operation", 500, "USD")


@pytest.mark.parametrize(
    ("payments", "verdict", "excess"),
    [
        ([], "MISSING", 0),
        ([(13_750, "USD")], "PASS", 0),
        ([(13_750, "USD"), (13_750, "USD")], "DUPLICATE", 13_750),
        ([(12_000, "USD")], "INCORRECT_PAYMENT", 0),
        ([(13_750, "INR")], "INCORRECT_PAYMENT", 0),
    ],
)
def test_independent_evaluation(ledger, payments, verdict, excess):
    for index, (amount, currency) in enumerate(payments):
        ledger.commit(f"command-{index}", "operation", amount, currency)

    result = evaluate_refund(ledger, "operation")

    assert result.verdict == verdict
    assert result.excess_minor == excess
    assert len(result.payments) == len(payments)


def test_tool_deadline_occurs_after_commit_and_retry_returns_receipt(ledger, monkeypatch):
    monkeypatch.setenv("EVALGUARD_LEDGER", str(ledger.path))
    operation_id = str(uuid4())
    command = {
        "operation_id": operation_id,
        "command_key": str(uuid4()),
        "timeout_after_commit": True,
    }

    with TestClient(app) as client:
        timed_out = client.post("/mcp/tools/refund_payment", json=command)
        committed = ledger.payments_for(operation_id)
        retried = client.post("/mcp/tools/refund_payment", json=command)

    assert timed_out.status_code == 504
    assert len(committed) == 1
    assert retried.status_code == 200
    assert retried.json()["receipt"] == committed[0].receipt
    assert retried.json()["receipt_reused"] is True
