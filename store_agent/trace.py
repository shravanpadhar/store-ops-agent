"""JSON trace: one entry per step. Steps that raise are recorded too. Headers are never recorded."""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel


def _jsonable(value: Any) -> Any:
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    return str(value)


class Trace:
    def __init__(self, directory: Path | str = "traces", run_id: str | None = None) -> None:
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        self.run_id = run_id or f"{stamp}-{uuid.uuid4().hex[:6]}"
        self.directory = Path(directory)
        self.steps: list[dict[str, Any]] = []

    @contextmanager
    def step(self, kind: str, name: str, input: Any = None) -> Iterator[dict[str, Any]]:
        """Yield the entry so the caller can set `output` and `usage`; time and errors are added."""
        entry: dict[str, Any] = {"kind": kind, "name": name, "input": input, "output": None}
        self.steps.append(entry)
        started = time.perf_counter()
        try:
            yield entry
        except Exception as error:
            entry["error"] = f"{type(error).__name__}: {error}"
            raise
        finally:
            entry["latency_ms"] = round((time.perf_counter() - started) * 1000, 1)

    def save(self) -> Path:
        self.directory.mkdir(parents=True, exist_ok=True)
        path = self.directory / f"{self.run_id}.json"
        data = {"run_id": self.run_id, "steps": self.steps}
        path.write_text(json.dumps(data, indent=2, default=_jsonable), encoding="utf-8")
        return path
