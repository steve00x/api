"""Small OddsPapi v4 client with per-endpoint rate limiting and retries."""
from __future__ import annotations

import logging
import time
from typing import Any

import httpx

log = logging.getLogger(__name__)

BASE_URL = "https://api.oddspapi.io/v4"

# Minimum seconds between two calls to the same endpoint (per API key).
# /sports and /bookmakers are documented at 0.5 s; others default to 1 s
# until we have their docs.
ENDPOINT_INTERVALS = {
    "/sports": 0.5,
    "/bookmakers": 0.5,
    "/markets": 1.0,
    "/account": 1.0,
    "/tournaments": 1.0,
}
DEFAULT_INTERVAL = 1.0


class OddsPapiError(RuntimeError):
    def __init__(self, status: int, body: str, path: str):
        super().__init__(f"OddsPapi {path} -> HTTP {status}: {body[:300]}")
        self.status = status
        self.body = body
        self.path = path


class OddsPapiClient:
    def __init__(
        self,
        api_key: str,
        base_url: str = BASE_URL,
        timeout: float = 20.0,
        max_retries: int = 5,
        transport: httpx.BaseTransport | None = None,
        intervals: dict[str, float] | None = None,
        sleep=time.sleep,
    ):
        if not api_key:
            raise ValueError("ODDSPAPI_API_KEY is empty")
        self._api_key = api_key
        self._http = httpx.Client(base_url=base_url, timeout=timeout, transport=transport)
        self._max_retries = max_retries
        self._intervals = {**ENDPOINT_INTERVALS, **(intervals or {})}
        self._last_call: dict[str, float] = {}
        self._sleep = sleep

    def close(self) -> None:
        self._http.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    # -- internals ---------------------------------------------------------
    def _throttle(self, path: str) -> None:
        interval = self._intervals.get(path, DEFAULT_INTERVAL)
        last = self._last_call.get(path)
        if last is not None:
            wait = interval - (time.monotonic() - last)
            if wait > 0:
                self._sleep(wait)
        self._last_call[path] = time.monotonic()

    def get(self, path: str, **params: Any) -> Any:
        params = {k: v for k, v in params.items() if v is not None}
        params["apiKey"] = self._api_key
        backoff = 1.0
        for attempt in range(1, self._max_retries + 1):
            self._throttle(path)
            try:
                resp = self._http.get(path, params=params)
            except httpx.TransportError as exc:
                log.warning("Network error on %s (attempt %d): %s", path, attempt, exc)
                if attempt == self._max_retries:
                    raise
                self._sleep(backoff)
                backoff = min(backoff * 2, 30)
                continue

            if resp.status_code == 200:
                return resp.json()
            if resp.status_code == 429 or resp.status_code >= 500:
                retry_after = resp.headers.get("Retry-After")
                wait = float(retry_after) if retry_after and retry_after.replace(".", "", 1).isdigit() else backoff
                log.warning("%s -> HTTP %d, retrying in %.1fs", path, resp.status_code, wait)
                if attempt == self._max_retries:
                    break
                self._sleep(wait)
                backoff = min(backoff * 2, 30)
                continue
            # 4xx other than 429: not retryable (bad key, bad params ...)
            raise OddsPapiError(resp.status_code, resp.text, path)
        raise OddsPapiError(resp.status_code, resp.text, path)

    # -- endpoints ---------------------------------------------------------
    def sports(self, language: str = "en") -> list[dict]:
        return self.get("/sports", language=language)

    def markets(self, **params: Any) -> Any:
        return self.get("/markets", **params)

    def bookmakers(self, **params: Any) -> Any:
        return self.get("/bookmakers", **params)

    def account(self) -> Any:
        """Plan details, including which bookmakers this key may request."""
        return self.get("/account")

    def tournaments(self, sport_id: int, **params: Any) -> Any:
        return self.get("/tournaments", sportId=sport_id, **params)

    def odds_by_tournaments(self, tournament_ids: list[int] | str, bookmakers: list[str] | str, **params: Any) -> Any:
        if not isinstance(tournament_ids, str):
            tournament_ids = ",".join(str(t) for t in tournament_ids)
        if not isinstance(bookmakers, str):
            bookmakers = ",".join(bookmakers)
        return self.get(
            "/odds-by-tournaments",
            tournamentIds=tournament_ids,
            bookmakers=bookmakers,
            oddsFormat="decimal",
            **params,
        )
