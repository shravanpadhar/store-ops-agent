"""HTTP client for the mock store. Retries 429 only; every other failure becomes StoreError."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

import httpx

Json = dict[str, Any]


class StoreError(Exception):
    """Any store call that did not produce a usable response."""


class StoreClient:
    """Typed reads plus a raw `request` for writes. `http` and `sleep` are injected for tests."""

    def __init__(
        self,
        http: httpx.Client,
        sleep: Callable[[float], None] = time.sleep,
        max_attempts: int = 5,
    ) -> None:
        if max_attempts < 1:
            raise ValueError("max_attempts must be at least 1")
        self._http = http
        self._max_attempts = max_attempts
        self.sleep = sleep
        self.retries = 0

    def request(self, method: str, path: str, **kwargs: Any) -> Any:
        """Send one request. Only 429 is retried: the store rejects it before any handler runs."""
        for attempt in range(1, self._max_attempts + 1):
            try:
                response = self._http.request(method, path, **kwargs)
            except httpx.TransportError as error:
                raise StoreError(f"{method} {path} -> no response: {error!r}") from error
            if response.status_code != 429:
                break
            if attempt < self._max_attempts:
                self.retries += 1
                retry_after = float(response.headers.get("Retry-After", 0))
                self.sleep(max(retry_after, 0.5 * 2 ** (attempt - 1)))
        if response.is_error:
            raise StoreError(f"{method} {path} -> {response.status_code}: {response.text}")
        return response.json()

    def products(self) -> list[Json]:
        return self.request("GET", "/products")

    def product(self, product_id: str) -> Json:
        return self.request("GET", f"/products/{product_id}")

    def metrics(self) -> list[Json]:
        return self.request("GET", "/metrics")

    def change_history(self) -> list[Json]:
        return self.request("GET", "/change-history")

    def restock_orders(self) -> list[Json]:
        return self.request("GET", "/restock-orders")
