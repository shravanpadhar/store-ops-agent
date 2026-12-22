"""Typed tools offered to the model. All read except propose_changes, which only checks policy."""

import json
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import cached_property
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from store_agent import analysis
from store_agent.client import StoreClient, StoreError
from store_agent.policy import PriceChange, RestockChange, StatusChange, check, parse_change

Date = Annotated[str, Field(pattern=r"^\d{4}-\d{2}-\d{2}$", description="YYYY-MM-DD, inclusive")]


@dataclass
class PlanItem:
    change: PriceChange | StatusChange | RestockChange
    evidence: str
    product: dict  # the product as it was when proposed, for the approval prompt


@dataclass
class Session:
    store: StoreClient
    plan: list[PlanItem] = field(default_factory=list)

    @cached_property
    def db(self) -> sqlite3.Connection:
        """All four endpoints in SQLite, read once, on first use."""
        s = self.store
        return analysis.load(s.products(), s.metrics(), s.change_history(), s.restock_orders())


class NoArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ComparePeriods(NoArgs):
    base_start: Date
    base_end: Date
    recent_start: Date
    recent_end: Date
    product_id: str | None = Field(None, description="Omit for the whole store")


class ProposedChange(NoArgs):
    kind: Literal["price", "status", "restock"]
    product_id: str
    reason: str = Field(description="Why, citing change IDs and tool numbers")
    evidence: str = Field(description="The tool numbers that support this change")
    price: float | None = Field(None, description="kind=price only: the new price")
    status: Literal["active", "hidden"] | None = Field(None, description="kind=status only")
    quantity: int | None = Field(None, description="kind=restock only: units to order")


class ProposeChanges(NoArgs):
    changes: list[ProposedChange]


def list_products(session: Session, _: NoArgs) -> list[dict]:
    """Catalog: id, name, price, unit_cost, stock, status, supplier_max_restock."""
    keys = ("id", "name", "price", "unit_cost", "stock", "status", "supplier_max_restock")
    return [{k: p[k] for k in keys} for p in session.store.products()]


def get_metrics(session: Session, _: NoArgs) -> dict:
    """Load the daily metrics into SQLite. Returns only the row count and date range: read the
    rows through compare_periods or find_issues."""
    sql = "SELECT COUNT(*) AS rows_loaded, MIN(date) AS first_date, MAX(date) AS last_date FROM metrics"
    return dict(session.db.execute(sql).fetchone())


def get_change_history(session: Session, _: NoArgs) -> list[dict]:
    """Audit log of price and status changes: id, time, product, actor, old and new value."""
    return session.store.change_history()


def list_restock_orders(session: Session, _: NoArgs) -> list[dict]:
    """All restock orders, with status open, received or cancelled."""
    return session.store.restock_orders()


def compare_periods(session: Session, args: ComparePeriods) -> dict:
    """Per-day views, orders, revenue, gross profit and conversion for two inclusive windows,
    their % changes, and which products lost revenue. Set product_id for one product."""
    return analysis.compare_periods(session.db, **args.model_dump())


def find_issues(session: Session, _: NoArgs) -> list[dict]:
    """Diagnosis computed in code: price changes still in effect that cut conversion by 30%+,
    hidden products that were selling, and stock under 7 days of cover. Each finding has a
    role: cause, urgent_risk or already_handled (an open restock order covers it)."""
    return analysis.find_issues(session.db)


def propose_changes(session: Session, args: ProposeChanges) -> list[dict]:
    """Propose fixes for human approval. Does NOT write. Replaces any earlier proposal.
    Returns the policy decision for each change; blocked changes are never shown to the human.
    Use these exact fields: {"changes":[{"kind":"price","product_id":"ID","price":12.5,"reason":
    "...","evidence":"..."}]}; kind=status uses "status", kind=restock uses "quantity"."""
    products = {p["id"]: p for p in session.store.products()}
    open_orders = [o for o in session.store.restock_orders() if o["status"] == "open"]
    plan, seen, decisions = [], set(), []
    for proposed in args.changes:
        decision = {"kind": proposed.kind, "product_id": proposed.product_id}
        try:
            change = parse_change(proposed.model_dump(exclude_none=True, exclude={"evidence"}))
        except ValidationError as error:
            decisions.append({**decision, "allowed": False, "violations": [_short(error)]})
            continue
        product = products.get(change.product_id)
        violations = check(change, product, open_orders) if product else ["unknown_product"]
        if (change.product_id, change.kind) in seen:
            violations.append("duplicate: one change of each kind per product")
        seen.add((change.product_id, change.kind))
        if not violations:
            plan.append(PlanItem(change, proposed.evidence, product))
        decisions.append({**decision, "allowed": not violations, "violations": violations})
    session.plan = plan
    return decisions


def _short(error: ValidationError) -> str:
    problems = (f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in error.errors())
    return "invalid: " + "; ".join(problems)


ToolFn = Callable[[Session, Any], Any]
TOOLS: dict[str, tuple[type[BaseModel], ToolFn]] = {f.__name__: (model, f) for model, f in [
    (NoArgs, list_products), (NoArgs, get_metrics), (NoArgs, get_change_history),
    (NoArgs, list_restock_orders), (ComparePeriods, compare_periods), (NoArgs, find_issues),
    (ProposeChanges, propose_changes)]}  # fmt: skip


def specs() -> list[dict]:
    """OpenAI-style tool definitions."""
    return [{"type": "function", "function": {"name": name, "parameters": model.model_json_schema(),
             "description": " ".join(fn.__doc__.split())}} for name, (model, fn) in TOOLS.items()]


def to_json(value: Any) -> str:
    """Tool results as the model receives them: compact, no spaces after separators."""
    return json.dumps(value, default=str, separators=(",", ":"))


def call(session: Session, name: str, arguments: str) -> tuple[Any, str | None]:
    """Run one tool. Returns (output, error). Bad names or arguments are errors, never raised."""
    if name not in TOOLS:
        return None, f"unknown tool {name!r}; available: {', '.join(TOOLS)}"
    model, function = TOOLS[name]
    try:
        args = model.model_validate(json.loads(arguments or "{}"))
    except (json.JSONDecodeError, ValidationError) as error:
        return None, f"bad arguments for {name}: {error}"
    try:
        return function(session, args), None
    except (StoreError, ValueError) as error:
        return None, f"{name} failed: {error}"
