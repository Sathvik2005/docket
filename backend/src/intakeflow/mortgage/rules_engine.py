"""Deterministic rule DSL: validation and evaluation. Pure functions, no I/O, no code execution.

A rule is `{"when": <node>, "then": [<action>...]}`. A node is `{"all": [...]}`, `{"any": [...]}`,
`{"not": node}` or a leaf `{"fact": "<path>", "op": "<op>", "value": ...}`. A fact that is missing
from the context never satisfies a condition (except `not_exists`): unknown is not true.
"""

import hashlib
import json
import re
from decimal import Decimal, InvalidOperation
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

from intakeflow.mortgage.taxonomy import (
    DOCUMENT_TYPE_CODES,
    EVENT_CODES,
    FACT_TYPES,
    PROGRAM_CODES,
    LifecycleStage,
)

MAX_DEPTH = 4
MAX_NODES = 40
OPS = {"eq", "ne", "lt", "le", "gt", "ge", "in", "not_in", "exists", "not_exists", "contains"}
ACTIONS = {"request_document", "flag_exception", "advance_stage"}
CASE_FACTS = {"case.stage", "case.status", "case.loan_purpose", "case.property_state"}
FIXED_FACTS = CASE_FACTS | {
    "program.code",
    "product.code",
    "product.version",
    "event.type",
    "event.category",
    "documents.types",
}
_REASON = re.compile(r"^[a-z][a-z0-9_]{2,47}$")


class RuleError(ValueError):
    """The rule definition is invalid."""


def _check_fact_path(path: str) -> None:
    if path in FIXED_FACTS:
        return
    parts = path.split(".")
    # fact.<fact_type>.<key>, where fact_type itself is "<group>.<name>"
    if parts[0] == "fact" and len(parts) == 4 and ".".join(parts[1:3]) in FACT_TYPES:
        if FACT_TYPES[".".join(parts[1:3])]:
            raise RuleError(f"rules may not use sensitive fact {'.'.join(parts[1:3])!r}")
        return
    raise RuleError(f"unknown fact path {path!r}")


def _check_node(node: Any, depth: int, count: list[int]) -> None:
    count[0] += 1
    if depth > MAX_DEPTH or count[0] > MAX_NODES:
        raise RuleError("condition tree is too deep or too large")
    if not isinstance(node, dict) or not node:
        raise RuleError("condition nodes must be objects")
    keys = set(node)
    if keys == {"all"} or keys == {"any"}:
        items = node.get("all", node.get("any"))
        if not isinstance(items, list) or not items:
            raise RuleError("all/any need a non-empty list")
        for item in items:
            _check_node(item, depth + 1, count)
    elif keys == {"not"}:
        _check_node(node["not"], depth + 1, count)
    elif keys <= {"fact", "op", "value"} and {"fact", "op"} <= keys:
        _check_fact_path(str(node["fact"]))
        op = node["op"]
        if op not in OPS:
            raise RuleError(f"unknown operator {op!r}")
        if op in ("exists", "not_exists"):
            if "value" in node:
                raise RuleError(f"{op} takes no value")
        elif "value" not in node:
            raise RuleError(f"{op} needs a value")
        elif op in ("in", "not_in") and not isinstance(node["value"], list):
            raise RuleError(f"{op} needs a list")
        _check_values(node)
    else:
        raise RuleError("unrecognised condition node")


def _check_values(leaf: dict[str, Any]) -> None:
    path, value = leaf["fact"], leaf.get("value")
    if leaf["op"] in ("exists", "not_exists"):
        return
    domains = {
        "event.type": EVENT_CODES,
        "program.code": PROGRAM_CODES,
        "case.stage": {s.value for s in LifecycleStage},
    }
    if path in domains:
        values = value if isinstance(value, list) else [value]
        bad = [v for v in values if v not in domains[path]]
        if bad:
            raise RuleError(f"{path}: unknown value(s) {bad}")
    if path == "documents.types" and leaf["op"] == "contains" and value not in DOCUMENT_TYPE_CODES:
        raise RuleError("documents.types: unknown document type")


class ActionSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: str
    params: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _check(self) -> "ActionSpec":
        if self.action not in ACTIONS:
            raise ValueError(f"unknown action {self.action!r}")
        p = self.params
        if self.action == "request_document":
            if set(p) != {"document_type"} or p["document_type"] not in DOCUMENT_TYPE_CODES:
                raise ValueError("request_document needs a known document_type")
        elif self.action == "flag_exception":
            if set(p) != {"reason_code"} or not _REASON.match(str(p["reason_code"])):
                raise ValueError("flag_exception needs a snake_case reason_code")
        elif self.action == "advance_stage" and (
            set(p) != {"stage"} or p["stage"] not in {s.value for s in LifecycleStage}
        ):
            raise ValueError("advance_stage needs a lifecycle stage")
        return self


class RuleSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    when: dict[str, Any]
    then: list[ActionSpec] = Field(min_length=1, max_length=10)

    @model_validator(mode="after")
    def _check(self) -> "RuleSpec":
        _check_node(self.when, 1, [0])
        return self


def parse(definition: dict[str, Any]) -> RuleSpec:
    try:
        return RuleSpec.model_validate(definition)
    except (ValueError, RuleError) as exc:
        raise RuleError(str(exc)) from exc


def config_hash(definition: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(definition, sort_keys=True).encode()).hexdigest()


# --- evaluation ------------------------------------------------------------------------


def _num(v: Any) -> Decimal | None:
    if isinstance(v, bool):
        return None
    try:
        return Decimal(str(v).replace(",", ""))
    except (InvalidOperation, ValueError):
        return None


def _compare(op: str, actual: Any, expected: Any) -> bool:
    a, b = _num(actual), _num(expected)
    if a is not None and b is not None:
        left: Any = a
        right: Any = b
    else:
        left, right = str(actual), str(expected)  # ISO dates and codes compare as text
    return bool(
        {
            "eq": left == right,
            "ne": left != right,
            "lt": left < right,
            "le": left <= right,
            "gt": left > right,
            "ge": left >= right,
        }[op]
    )


def _leaf(node: dict[str, Any], ctx: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
    path, op = node["fact"], node["op"]
    present = path in ctx and ctx[path] is not None
    actual = ctx.get(path)
    trace: dict[str, Any] = {"fact": path, "op": op, "present": present}
    if "value" in node:
        trace["expected"] = node["value"]
    if present:
        trace["actual"] = actual
    if op == "not_exists":
        return (not present), trace
    if not present:
        return False, trace
    if op == "exists":
        return True, trace
    expected = node["value"]
    if op == "in":
        return actual in expected, trace
    if op == "not_in":
        return actual not in expected, trace
    if op == "contains":
        return isinstance(actual, list) and expected in actual, trace
    return _compare(op, actual, expected), trace


def _eval(node: dict[str, Any], ctx: dict[str, Any], trace: list[Any]) -> bool:
    if "all" in node:
        results = [_eval(n, ctx, trace) for n in node["all"]]
        return all(results)
    if "any" in node:
        results = [_eval(n, ctx, trace) for n in node["any"]]
        return any(results)
    if "not" in node:
        return not _eval(node["not"], ctx, trace)
    ok, entry = _leaf(node, ctx)
    trace.append({**entry, "result": ok})
    return ok


def evaluate(spec: RuleSpec, context: dict[str, Any]) -> tuple[bool, list[Any]]:
    trace: list[Any] = []
    return _eval(spec.when, context, trace), trace
