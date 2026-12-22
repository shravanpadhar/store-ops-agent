"""Agent loop with a scripted model: no key, no network."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from store_agent import tools
from store_agent.agent import MAX_MODEL_CALLS, execute_plan, investigate, report
from store_agent.cli import is_yes
from store_agent.llm import LLM, LLMError
from store_agent.tools import Session
from store_agent.trace import Trace

THREE_FIXES = [
    {"kind": "price", "product_id": "SKU-001", "price": 99.0, "reason": "undo CHG-003",
     "evidence": "conversion 7.68% -> 1.66%"},
    {"kind": "status", "product_id": "SKU-014", "status": "active", "reason": "undo CHG-004",
     "evidence": "1742.76 a day before it was hidden"},
    {"kind": "restock", "product_id": "SKU-008", "quantity": 384, "reason": "low cover",
     "evidence": "105 in stock, 34.9 orders a day"},
]  # fmt: skip


def calls(*pairs: tuple[str, Any]) -> dict:
    return {"role": "assistant", "content": "", "tool_calls": [
        {"id": f"c{i}", "type": "function",
         "function": {"name": name, "arguments": args if isinstance(args, str) else json.dumps(args)}}
        for i, (name, args) in enumerate(pairs)
    ]}  # fmt: skip


def answer(text: str) -> dict:
    return {"role": "assistant", "content": text}


class ScriptedModel:
    """Replays fixed replies and keeps every message list it was sent."""

    def __init__(self, *replies: dict) -> None:
        self.replies = list(replies)
        self.seen: list[list[dict]] = []

    def __call__(self, messages: list[dict], specs: list[dict]) -> tuple[dict, dict]:
        self.seen.append(list(messages))
        reply = self.replies.pop(0) if self.replies else calls(("list_products", {}))
        return reply, {"prompt_tokens": 100, "completion_tokens": 10, "total_tokens": 110}


def full_script(proposals: list[dict] = THREE_FIXES) -> ScriptedModel:
    return ScriptedModel(
        calls(("list_products", {}), ("get_metrics", {}), ("get_change_history", {}),
              ("list_restock_orders", {})),
        calls(("compare_periods", {"base_start": "2026-11-01", "base_end": "2026-11-19",
                                   "recent_start": "2026-11-21", "recent_end": "2026-11-30"}),
              ("find_issues", {})),
        calls(("propose_changes", {"changes": proposals})),
        answer("Revenue fell 18.81%. Causes: SKU-001 (CHG-003), SKU-014 (CHG-004)."),
    )  # fmt: skip


def run(store, model: ScriptedModel, approve=lambda item: True) -> tuple[str, int, Trace, list]:
    session = Session(store.client())
    trace = Trace(directory=".unused")
    text = investigate("Why is revenue down?", session, model, trace)
    results = execute_plan(session, approve, trace)
    report_text, code = report(results)
    return text + "\n" + report_text, code, trace, results


def test_full_run_three_fixes_verified(store) -> None:
    text, code, trace, results = run(store, full_script())
    assert [r.outcome for r in results] == ["verified"] * 3
    assert text.endswith("SUCCESS") and code == 0
    assert {"model", "tool", "approval", "write"} <= {s["kind"] for s in trace.steps}
    assert all("usage" in s for s in trace.steps if s["kind"] == "model")
    metrics_step = next(s for s in trace.steps if s["name"] == "get_metrics")
    assert metrics_step["output"]["rows_loaded"] == 600  # the model gets a summary, not rows


def test_always_mode_is_reported_incomplete(store) -> None:
    store.faults(silent_price_fail_mode="always")
    text, code, _, results = run(store, full_script())
    assert results[0].outcome == "failed"
    assert "INCOMPLETE: 2 of 3 approved changes verified" in text
    assert "SUCCESS" not in text
    assert code == 1


def test_everything_rejected_writes_nothing(store) -> None:
    store.faults(rate_limit_every=0)
    before = store.http.get("/products").json(), store.http.get("/restock-orders").json()
    store.faults(rate_limit_every=7)
    text, code, trace, _ = run(store, full_script(), approve=lambda item: False)
    store.faults(rate_limit_every=0)
    assert (store.http.get("/products").json(), store.http.get("/restock-orders").json()) == before
    assert text.endswith("NO CHANGES APPLIED") and code == 0
    assert not any(s["kind"] == "write" for s in trace.steps)


def test_blocked_proposal_is_never_shown_to_the_human(store) -> None:
    proposals = [*THREE_FIXES,
                 {"kind": "price", "product_id": "SKU-002", "price": 20.0, "reason": "r",
                  "evidence": "e"},
                 {"kind": "restock", "product_id": "SKU-019", "quantity": 50, "reason": "r",
                  "evidence": "e"}]  # fmt: skip
    model, shown = full_script(proposals), []
    run(store, model, approve=lambda item: shown.append(item.change.product_id) or True)
    assert shown == ["SKU-001", "SKU-014", "SKU-008"]
    decisions = json.loads(model.seen[3][-1]["content"])  # what the model was told
    blocked = {d["product_id"]: d["violations"] for d in decisions if not d["allowed"]}
    assert blocked["SKU-002"][0].startswith("below_unit_cost")
    assert "RO-002" in blocked["SKU-019"][0]


def test_unknown_tool_and_bad_arguments_do_not_stop_the_run(store) -> None:
    model = ScriptedModel(
        calls(("delete_store", {}), ("compare_periods", "{not json"),
              ("compare_periods", {"base_start": "Nov 1"})),
        answer("done"),
    )  # fmt: skip
    session, trace = Session(store.client()), Trace(directory=".unused")
    assert investigate("go", session, model, trace) == "done"
    errors = [json.loads(m["content"])["error"] for m in model.seen[1] if m["role"] == "tool"]
    assert errors[0].startswith("unknown tool")
    assert all(e.startswith("bad arguments") for e in errors[1:])


def test_loop_stops_after_the_call_limit(store) -> None:
    model = ScriptedModel()  # never answers, always calls a tool
    text = investigate("go", Session(store.client()), model, Trace(directory=".unused"))
    assert len(model.seen) == MAX_MODEL_CALLS
    assert text.startswith("Stopped")


def test_propose_changes_replaces_the_plan_and_refuses_duplicates(store) -> None:
    session = Session(store.client())
    tools.call(session, "propose_changes", json.dumps({"changes": THREE_FIXES}))
    assert len(session.plan) == 3
    twice = [THREE_FIXES[0], {**THREE_FIXES[0], "price": 100.0}]
    decisions, error = tools.call(session, "propose_changes", json.dumps({"changes": twice}))
    assert error is None
    assert [d["allowed"] for d in decisions] == [True, False]
    assert [i.change.product_id for i in session.plan] == ["SKU-001"]


def test_proposal_with_fields_for_another_kind_is_refused(store) -> None:
    session = Session(store.client())
    bad = {**THREE_FIXES[1], "price": 1.0}  # a status change carrying a price
    decisions, _ = tools.call(session, "propose_changes", json.dumps({"changes": [bad]}))
    assert decisions[0]["allowed"] is False and session.plan == []


@pytest.mark.parametrize(("answer_text", "approved"), [
    ("y", True), ("yes", True), (" YES ", True), ("", False), ("n", False), ("yess", False),
    ("sure", False),
])  # fmt: skip
def test_only_y_or_yes_approves(answer_text: str, approved: bool) -> None:
    assert is_yes(answer_text) is approved


def test_llm_waits_out_429_and_never_leaks_the_key() -> None:
    replies = [httpx.Response(429, headers={"retry-after": "3"}),
               httpx.Response(200, json={"choices": [{"message": {
                   "role": "assistant", "content": "<think>hidden</think>ok", "reasoning": "x"}}],
                   "usage": {"total_tokens": 5}})]  # fmt: skip
    sent: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return replies.pop(0)

    slept: list[float] = []
    llm = LLM("https://llm.test/v1", "m", "gsk_secret", http=httpx.Client(
        transport=httpx.MockTransport(handler)), sleep=slept.append)  # fmt: skip
    message, usage = llm([{"role": "user", "content": "hi"}], [])
    assert message == {"role": "assistant", "content": "ok"}
    assert usage == {"total_tokens": 5} and slept == [3.0]
    body = json.loads(sent[0].content)
    assert (body["temperature"], body["max_tokens"]) == (0, 1000)
    assert sent[0].headers["Authorization"] == "Bearer gsk_secret"  # the header is the only place
    assert all(b"gsk_secret" not in r.content for r in sent)
    assert "gsk_secret" not in str(message) + str(usage)


def test_llm_flags_an_answer_cut_off_by_max_tokens() -> None:
    reply = {"choices": [{"message": {"role": "assistant", "content": "Root causes: SKU-0"},
                          "finish_reason": "length"}]}  # fmt: skip
    http = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, json=reply)))
    message, _ = LLM("https://llm.test/v1", "m", "k", max_tokens=50, http=http)([], [])
    # The note has no digits, so the grounding check never flags the code's own words.
    assert message["content"].endswith("[Answer cut off: the model reached its max_tokens limit.]")


def test_llm_from_env_needs_a_key(monkeypatch) -> None:
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    with pytest.raises(LLMError, match="LLM_API_KEY"):
        LLM.from_env()


def test_ungrounded_answer_gets_one_repair_turn(store) -> None:
    model = ScriptedModel(calls(("find_issues", {})), answer("Revenue fell 23.5%."),
                          answer("SKU-008 has 3.0 days of cover."))  # fmt: skip
    trace = Trace(directory=".unused")
    text = investigate("Why?", Session(store.client()), model, trace)
    assert text == "SKU-008 has 3.0 days of cover."
    repair = model.seen[-1][-1]
    assert repair["role"] == "user" and "23.5" in repair["content"]
    checks = [s["output"] for s in trace.steps if s["kind"] == "grounding"]
    assert checks == [["23.5"], []]


def test_still_ungrounded_after_repair_is_flagged_not_hidden(store) -> None:
    model = ScriptedModel(answer("Revenue fell 23.5%."), answer("Revenue fell 24%."),
                          answer("never requested"))  # fmt: skip
    text = investigate("Why?", Session(store.client()), model, Trace(directory=".unused"))
    assert text == "WARNING: not found in any tool result: 24\n\nRevenue fell 24%."
    assert len(model.seen) == 2  # exactly one repair turn, never a loop


def test_llm_returns_gemini_thought_signature_and_nothing_extra_for_groq() -> None:
    signed = {"id": "c1", "type": "function", "index": 0,
              "function": {"name": "find_issues", "arguments": "{}"},
              "extra_content": {"google": {"thought_signature": "sig"}}}  # fmt: skip
    plain = {key: value for key, value in signed.items() if key != "extra_content"}
    for call, expected in [(signed, {"google": {"thought_signature": "sig"}}), (plain, None)]:
        reply = {"choices": [{"message": {"role": "assistant", "tool_calls": [call]},
                              "finish_reason": "tool_calls"}]}  # fmt: skip
        http = httpx.Client(transport=httpx.MockTransport(lambda r, b=reply: httpx.Response(200, json=b)))
        message, _ = LLM("https://llm.test/v1", "m", "k", http=http)([], [])
        kept = message["tool_calls"][0]
        assert kept.get("extra_content") == expected
        assert "index" not in kept  # other provider-only fields are still dropped


def test_empty_final_answer_never_passes_the_grounding_check(store) -> None:
    model = ScriptedModel(answer(""), answer("   "), answer("never requested"))
    text = investigate("Why?", Session(store.client()), model, Trace(directory=".unused"))
    assert text.startswith("WARNING: not found in any tool result: (empty answer)")
    assert len(model.seen) == 2
