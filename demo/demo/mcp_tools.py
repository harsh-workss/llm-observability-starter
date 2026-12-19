
"""Local MCP-style tools for the Customer Support demo.

These endpoints simulate a separate tool service. The agent will call
them over HTTP so attendees can implement traceparent propagation.
"""
import uuid
from dataclasses import asdict
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from .refunds import CommandConflict, DEMO_AMOUNT_MINOR, DEMO_CURRENCY, ToolRefundFault
from .telemetry import capture, ObservedRoute, get_signals

router = APIRouter(prefix="/mcp/tools", tags=["MCP Tools"], route_class=ObservedRoute)


# -------------------------------------------------------------------
# Customer Support Knowledge Base
# -------------------------------------------------------------------

POLICIES = {
    "refund": {
        "title": "Refund Policy",
        "content": (
            "Customers can request a refund within 30 days of purchase. "
            "Refund requests must include the order ID. Approved refunds "
            "are returned to the original payment method within 5-7 business days."
        ),
    },
    "billing": {
        "title": "Billing Support SLA",
        "content": (
            "Billing queries receive an initial response within 24 business "
            "hours. Duplicate charges and failed payments are treated as "
            "high-priority billing incidents."
        ),
    },
    "escalation": {
        "title": "Ticket Escalation",
        "content": (
            "Customers can request escalation when an issue remains "
            "unresolved after the initial support response. Critical "
            "account access and payment issues should be marked urgent."
        ),
    },
}

PRICING = {
    "basic": {
        "name": "Basic",
        "monthly_price": 19,
        "currency": "USD",
        "features": ["1 user"],
    },
    "pro": {
        "name": "Pro",
        "monthly_price": 49,
        "currency": "USD",
        "features": ["5 users"],
    },
    "enterprise": {
        "name": "Enterprise",
        "monthly_price": None,
        "currency": "USD",
        "features": ["Custom pricing", "Dedicated support"],
    },
}

class PolicyRequest(BaseModel):
    topic: str = Field(min_length=1)


class PricingRequest(BaseModel):
    tier: str = Field(min_length=1)


class TicketRequest(BaseModel):
    customer_email: str
    issue: str = Field(min_length=1)
    priority: str = "normal"


class RefundCommand(BaseModel):
    operation_id: uuid.UUID
    command_key: uuid.UUID
    timeout_after_commit: bool = False
    fault: ToolRefundFault | None = None


@router.post("/refund_payment")
def refund_payment(command: RefundCommand, request: Request) -> dict[str, Any]:
    ledger = request.app.state.refund_ledger
    signals = get_signals()
    with signals.span("mcp.tool.execute", {"mcp.tool.name": "refund_payment"}) as tool_span:
        if command.fault == "timeout_before_commit":
            capture("timeout_before_commit", status=504)
            tool_span.add_event("refund.timeout_before_commit")
            signals.evidence("refund_timeout_before_commit", warning=True, tool="refund_payment")
            raise HTTPException(504, "Injected deadline before payment commit")
        if command.fault == "missing_payment":
            capture("payment_skipped")
            tool_span.add_event("refund.payment_skipped")
            signals.evidence("refund_payment_skipped", warning=True, tool="refund_payment")
            return {"accepted": True, "receipt": None, "receipt_reused": False}

        amount = DEMO_AMOUNT_MINOR + 2_500 if command.fault == "wrong_amount" else DEMO_AMOUNT_MINOR
        currency = "INR" if command.fault == "wrong_currency" else DEMO_CURRENCY
        with signals.span("refund.ledger.write") as write_span:
            try:
                payment, created = ledger.commit(
                    str(command.command_key), str(command.operation_id),
                    amount, currency,
                )
            except CommandConflict:
                capture("command_conflict", key=str(command.command_key), status=409)
                write_span.add_event("refund.command_conflict")
                signals.evidence("refund_command_conflict", warning=True, tool="refund_payment")
                raise HTTPException(409, "Conflicting synthetic refund command") from None
            event = "ledger_commit" if created else "receipt_reused"
            capture(event, key=str(command.command_key), receipt=payment.receipt,
                    amount_minor=payment.amount_minor, currency=payment.currency)
            signals.evidence(event, tool="refund_payment", amount_minor=payment.amount_minor,
                             currency=payment.currency)
            write_span.add_event("ledger.commit" if created else "ledger.receipt_reused", {
                "refund.amount_minor": payment.amount_minor, "refund.currency": payment.currency,
            })
        if created and command.timeout_after_commit:
            capture("timeout_after_commit", status=504)
            tool_span.add_event("refund.timeout_after_commit")
            signals.evidence("refund_timeout", warning=True, tool="refund_payment",
                             amount_minor=payment.amount_minor, currency=payment.currency)
            raise HTTPException(504, "Injected deadline after payment commit")
    return {**asdict(payment), "receipt_reused": not created}


@router.post("/lookup_policy")
async def lookup_policy(request: PolicyRequest) -> dict[str, Any]:
    """Look up a Customer Support policy."""
    topic = request.topic.lower().strip()

    for key, policy in POLICIES.items():
        if key in topic or topic in key:
            return {"found": True, **policy}

    return {
        "found": False,
        "message": "No matching policy was found.",
    }


@router.post("/lookup_pricing")
async def lookup_pricing(request: PricingRequest) -> dict[str, Any]:
    """Look up a subscription plan."""
    tier = request.tier.lower().strip()
    pricing = PRICING.get(tier)

    if not pricing:
        return {
            "found": False,
            "message": "Pricing tier not found.",
            "available_tiers": list(PRICING.keys()),
        }

    return {"found": True, **pricing}


@router.post("/create_ticket")
async def create_ticket(request: TicketRequest) -> dict[str, Any]:
    """Create a simulated support ticket."""

    return {
        "created": True,
        "ticket_id": f"TKT-{uuid.uuid4().hex[:8].upper()}",
        "customer_email": request.customer_email,
        "issue": request.issue,
        "priority": request.priority,
        "status": "open",
        "message": "Your support ticket has been created.",
    }
