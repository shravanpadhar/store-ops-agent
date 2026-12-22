"""Shared harness: in-process store, fake clock, instant sleep. No server, no real waiting."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from store_agent.client import StoreClient
from store_api.app import create_app

# The kit's defaults, set explicitly so a STORE_* variable in the shell cannot change a test.
KIT_DEFAULT_FAULTS = {
    "rate_limit_every": 7,
    "silent_price_fail_mode": "first_write",
    "status_lag_seconds": 2.0,
}


class Harness:
    def __init__(self) -> None:
        self.now = 1000.0
        self.slept: list[float] = []
        self.http = TestClient(create_app(clock=lambda: self.now))
        self.reset()

    def sleep(self, seconds: float) -> None:
        """Advance the fake clock instead of waiting."""
        self.slept.append(seconds)
        self.now += seconds

    def reset(self) -> None:
        """Reset first, faults second: /admin/reset reloads faults from environment variables."""
        assert self.http.post("/admin/reset").status_code == 200
        self.faults(**KIT_DEFAULT_FAULTS)

    def faults(self, **config: Any) -> dict[str, Any]:
        response = self.http.post("/admin/faults", json=config)
        assert response.status_code == 200, response.text
        return response.json()

    def client(self, **kwargs: Any) -> StoreClient:
        return StoreClient(self.http, sleep=self.sleep, **kwargs)


@pytest.fixture
def store() -> Iterator[Harness]:
    harness = Harness()
    yield harness
    harness.http.close()
