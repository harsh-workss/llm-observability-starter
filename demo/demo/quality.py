"""Evaluate retrieved evidence and answer facts independently of the model."""

import csv
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path

from llm_obs.privacy import redact_pii


@dataclass(frozen=True)
class Case:
    question: str
    intent: str
    source: str
    facts: tuple[str, ...]


def bundled_cases() -> tuple[Case, ...]:
    path = Path(__file__).with_name("fixtures") / "support.json"
    rows = json.loads(path.read_text(encoding="utf-8"))
    return tuple(Case(row["question"], row["intent"], row["source"], tuple(row["facts"])) for row in rows)


def bitext_cases(path: Path, references: tuple[Case, ...], per_intent: int = 3) -> tuple[Case, ...]:
    supported = {case.intent: case for case in references if case.intent in {
        "check_refund_policy", "payment_issue", "contact_human_agent",
    }}
    counts = dict.fromkeys(supported, 0)
    sample = []
    seen = {case.question.casefold() for case in references}
    with path.open(encoding="utf-8-sig", newline="") as source:
        rows = csv.DictReader(source)
        if not {"instruction", "intent"}.issubset(rows.fieldnames or ()):
            raise ValueError("Bitext CSV requires instruction and intent columns")
        for row in rows:
            intent = row["intent"]
            if intent not in supported or counts[intent] >= per_intent:
                continue
            question = redact_pii(row["instruction"].strip())
            if not question or "{{" in question or question.casefold() in seen:
                continue
            reference = supported[intent]
            sample.append(Case(question, intent, reference.source, reference.facts))
            counts[intent] += 1
            seen.add(question.casefold())
            if all(count == per_intent for count in counts.values()):
                break
    if not sample:
        raise ValueError("The Bitext CSV contains no supported customer-support prompts")
    return tuple(sample)


CASES = bundled_cases()
if dataset_path := os.getenv("EVALGUARD_BITEXT_CSV"):
    CASES += bitext_cases(Path(dataset_path), CASES)

_FACTS_BY_SOURCE = {case.source: case.facts for case in CASES}
_CASE_BY_QUESTION = {case.question.casefold(): case for case in CASES}


def find_case(question: str) -> Case | None:
    return _CASE_BY_QUESTION.get(question.strip().casefold())


def retrieval_verdict(question: str, documents: list[dict[str, str]]) -> str:
    case = find_case(question)
    source_ids = {document["id"] for document in documents}
    if not source_ids & _FACTS_BY_SOURCE.keys() or (case and case.source not in source_ids):
        return "poor"
    return "pass" if case else "unscored"


def answer_verdict(question: str, documents: list[dict[str, str]], answer: str) -> str:
    if not answer.strip():
        return "empty"
    normalized = re.sub(r"\s+", " ", answer.casefold())
    case = find_case(question)
    if case:
        expected_source_present = any(document["id"] == case.source for document in documents)
        if expected_source_present and all(fact in normalized for fact in case.facts):
            return "pass"
        return "ungrounded"

    if any(
        all(fact in normalized for fact in _FACTS_BY_SOURCE[document["id"]])
        for document in documents if document["id"] in _FACTS_BY_SOURCE
    ):
        return "unscored"
    if any(text in normalized for text in ("could not find", "don't have enough information")):
        return "unscored"
    return "ungrounded"
