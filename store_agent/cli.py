"""Entry point: investigate, ask the human about each change, apply, report. Always saves a trace."""

from __future__ import annotations

import os
import sys

import httpx

from store_agent.agent import describe, execute_plan, investigate, report
from store_agent.client import StoreClient, StoreError
from store_agent.llm import LLM, LLMError
from store_agent.tools import PlanItem, Session
from store_agent.trace import Trace

DEFAULT_REQUEST = (
    "Revenue is down about 20% recently even though traffic is roughly flat. "
    "Find out why and propose fixes."
)


def is_yes(answer: str) -> bool:
    """Only an explicit y or yes approves. Enter or anything else means no."""
    return answer.strip().lower() in {"y", "yes"}


def ask(item: PlanItem) -> bool:
    print("\n" + describe(item))
    if not sys.stdin.isatty():
        print("  No terminal to ask: treated as no.")
        return False
    try:
        return is_yes(input("  Apply this change? [y/N] "))
    except EOFError:
        return False


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")  # model text can contain characters cp1252 lacks
    api_key = os.environ.get("LLM_API_KEY", "")
    if not api_key:
        print("LLM_API_KEY is not set. Copy .env.example to .env, add your key, and run with "
              "`uv run --env-file .env store-agent`.")  # fmt: skip
        return 2
    llm = LLM(
        base_url=os.environ.get("LLM_BASE_URL", "https://api.groq.com/openai/v1"),
        model=os.environ.get("LLM_MODEL", "qwen/qwen3.8-27b"),
        api_key=api_key,
    )
    request = " ".join(sys.argv[1:]) or DEFAULT_REQUEST
    trace = Trace()
    store_url = os.environ.get("STORE_BASE_URL", "http://127.0.0.1:8100")
    try:
        with httpx.Client(base_url=store_url, timeout=10) as http:
            session = Session(StoreClient(http))
            with trace.step("request", "manager", request) as entry:
                entry["output"] = {"model": llm.model, "store": store_url}
            print(investigate(request, session, llm, trace))
            if not session.plan:
                print("\nNo changes were proposed.")
            results = execute_plan(session, ask, trace)
            text, code = report(results)
            with trace.step("report", "results", None) as entry:
                entry["output"] = text
            print("\n" + text)
            return code
    except (LLMError, StoreError) as error:
        print(f"\nRun stopped: {error}")
        return 1
    finally:
        print(f"\nTrace saved: {trace.save()}")
