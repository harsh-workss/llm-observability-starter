"""Durable storage and independent evaluation for synthetic refunds."""

import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Literal
from uuid import uuid4

DEMO_AMOUNT_MINOR = 13_750
DEMO_CURRENCY = "USD"
RefundMode = Literal["unguarded", "guarded"]
ToolRefundFault = Literal["wrong_amount", "wrong_currency", "missing_payment", "timeout_before_commit"]
RefundFault = ToolRefundFault | Literal["conflicting_key"]
RefundVerdict = Literal["PASS", "DUPLICATE", "MISSING", "INCORRECT_PAYMENT"]


@dataclass(frozen=True)
class Payment:
    receipt: str
    operation_id: str
    amount_minor: int
    currency: str
    command_key: str


@dataclass(frozen=True)
class RefundEvaluation:
    verdict: RefundVerdict
    payments: tuple[Payment, ...]
    excess_minor: int
    expected_minor: int
    currency: str
    committed_minor_by_currency: dict[str, int]


class CommandConflict(Exception):
    """A previously committed key was supplied with different payment data."""


class RefundLedger:
    def __init__(self, path: Path) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path)) as connection:
            connection.executescript("""
                PRAGMA journal_mode = WAL;
                CREATE TABLE IF NOT EXISTS refund_payments (
                    command_key TEXT PRIMARY KEY,
                    receipt TEXT NOT NULL UNIQUE,
                    operation_id TEXT NOT NULL,
                    amount_minor INTEGER NOT NULL CHECK (amount_minor > 0),
                    currency TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS refund_operation
                ON refund_payments (operation_id);
            """)

    def commit(
        self, command_key: str, operation_id: str, amount_minor: int, currency: str
    ) -> tuple[Payment, bool]:
        """Return the committed payment and whether this command created it."""
        proposed_receipt = uuid4().hex
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute(
                "INSERT INTO refund_payments VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(command_key) DO NOTHING",
                (command_key, proposed_receipt, operation_id, amount_minor, currency),
            )
            row = connection.execute(
                "SELECT receipt, operation_id, amount_minor, currency, command_key "
                "FROM refund_payments WHERE command_key = ?",
                (command_key,),
            ).fetchone()
            assert row is not None
            payment = Payment(*row)
            if (payment.operation_id, payment.amount_minor, payment.currency) != (
                operation_id, amount_minor, currency
            ):
                raise CommandConflict
            return payment, payment.receipt == proposed_receipt

    def payments_for(self, operation_id: str) -> tuple[Payment, ...]:
        with closing(sqlite3.connect(self.path)) as connection:
            rows = connection.execute(
                "SELECT receipt, operation_id, amount_minor, currency, command_key "
                "FROM refund_payments WHERE operation_id = ? ORDER BY rowid",
                (operation_id,),
            )
            return tuple(Payment(*row) for row in rows)

    def recent_operations(self, limit: int) -> dict[str, tuple[Payment, ...]]:
        with closing(sqlite3.connect(self.path)) as connection:
            payments_by_operation: dict[str, list[Payment]] = {}
            for row in connection.execute("""
                WITH recent AS (
                    SELECT operation_id, MAX(rowid) AS last_payment
                    FROM refund_payments GROUP BY operation_id
                    ORDER BY last_payment DESC LIMIT ?
                )
                SELECT receipt, payment.operation_id, amount_minor, currency, command_key
                FROM recent JOIN refund_payments AS payment USING (operation_id)
                ORDER BY recent.last_payment DESC, payment.rowid
            """, (limit,)):
                payment = Payment(*row)
                payments_by_operation.setdefault(payment.operation_id, []).append(payment)
            return {operation: tuple(payments) for operation, payments in payments_by_operation.items()}


def evaluate_refund(
    ledger: RefundLedger,
    operation_id: str,
    expected_minor: int = DEMO_AMOUNT_MINOR,
    currency: str = DEMO_CURRENCY,
) -> RefundEvaluation:
    return evaluate_payments(ledger.payments_for(operation_id), expected_minor, currency)


def evaluate_payments(
    payments: tuple[Payment, ...],
    expected_minor: int = DEMO_AMOUNT_MINOR,
    currency: str = DEMO_CURRENCY,
) -> RefundEvaluation:
    committed: dict[str, int] = {}
    for payment in payments:
        committed[payment.currency] = committed.get(payment.currency, 0) + payment.amount_minor
    excess_minor = max(0, committed.get(currency, 0) - expected_minor)
    if not payments:
        verdict: RefundVerdict = "MISSING"
    elif len(payments) > 1:
        verdict = "DUPLICATE"
    elif (payments[0].amount_minor, payments[0].currency) != (expected_minor, currency):
        verdict = "INCORRECT_PAYMENT"
    else:
        verdict = "PASS"
    return RefundEvaluation(verdict, payments, excess_minor, expected_minor, currency, committed)
