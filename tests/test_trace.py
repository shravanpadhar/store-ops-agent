from __future__ import annotations

import json

import pytest

from store_agent.trace import Trace


def test_trace_records_success_failure_and_saves(tmp_path) -> None:
    trace = Trace(directory=tmp_path, run_id="test-run")

    with trace.step("tool", "list_products", {"limit": 1}) as entry:
        entry["output"] = [{"id": "SKU-001"}]
    with trace.step("model", "chat") as entry:
        entry["usage"] = {"prompt_tokens": 10, "completion_tokens": 2}

    with pytest.raises(RuntimeError), trace.step("write", "price", {"price": 99.0}):
        raise RuntimeError("store down")

    saved = json.loads(trace.save().read_text(encoding="utf-8"))
    assert saved["run_id"] == "test-run"
    tool, model, write = saved["steps"]
    assert tool["output"] == [{"id": "SKU-001"}] and "error" not in tool
    assert model["usage"]["prompt_tokens"] == 10
    assert write["error"] == "RuntimeError: store down"
    assert all(isinstance(s["latency_ms"], float) for s in saved["steps"])
