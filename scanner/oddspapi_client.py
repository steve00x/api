"""Small OddsPapi v4 client with per-endpoint rate limiting and retries."""
from __future__ import annotations

import logging
import time
from typing import Any

import httpx

log = logging.getLogger(__name__)

BASE_URL = "https://api.oddspapi.io/v4"

# Minimum seconds between two calls to the same endpoint, per API key
# (docs: oddspapi.io/docs/errors#rate-limits). Calls to different endpoints
# do not slow each other down. A call refused with 429 still uses quota.
ENDPOINT_INTERVALS = {
    "/odds": 0.25,
    "/fixture": 0.25,
    "/historical-odds": 3.0,
}
DEFAULT_INTERVAL = 0.5  # every other v4 endpoint


class OddsPapiError(RuntimeError):
    def __init__(self, status: int, body: str, path: str, code: str | None = None):
        super().__init__(f"OddsPapi {path} -> HTTP {status} {code or ''}: {body[:300]}")
        self.status = status
        self.body = body
        self.path = path
        self.code = code


class QuotaExceeded(OddsPapiError):
    """REQUEST_LIMIT_EXCEEDED: the plan's request quota is used up. Retrying does not help."""


def _error_info(resp: httpx.Response) -> tuple[str | None, float | None]:
    """Return (error.code, retryMs in seconds) from an OddsPapi error body."""
    try:
        body = resp.json()
        err = body.get("error", body)  # docs show both nested and top-level shapes
    except (ValueError, AttributeError):
        return None, None
    if not isinstance(err, dict):
        return None, None
    retry_ms = err.get("retryMs")
    return err.get("code"), (retry_ms / 1000.0 if isinstance(retry_ms, (int, float)) else None)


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
            code, retry_s = _error_info(resp)
            if resp.status_code == 429 and code == "REQUEST_LIMIT_EXCEEDED":
                raise QuotaExceeded(resp.status_code, resp.text, path, code)
            if resp.status_code == 429 or resp.status_code >= 500:
                wait = retry_s if retry_s is not None else backoff
                log.warning("%s -> HTTP %d %s, retrying in %.2fs", path, resp.status_code, code or "", wait)
                if attempt == self._max_retries:
                    break
                self._sleep(wait)
                backoff = min(backoff * 2, 30)
                continue
            # Other 4xx (bad key, restricted bookmaker, bad params): not retryable.
            raise OddsPapiError(resp.status_code, resp.text, path, code)
        raise OddsPapiError(resp.status_code, resp.text, path, code)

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

    def fixtures(self, **params: Any) -> Any:
        return self.get("/fixtures", **params)

    def odds(self, fixture_id: str, bookmakers: list[str] | str | None = None, **params: Any) -> Any:
        if bookmakers is not None and not isinstance(bookmakers, str):
            bookmakers = ",".join(bookmakers)
        return self.get("/odds", fixtureId=fixture_id, bookmakers=bookmakers, **params)

    def odds_by_tournaments(self, tournament_ids: list[int] | str, bookmaker: str, **params: Any) -> list[dict]:
        """Odds for every upcoming fixture of up to 5 tournaments, for exactly ONE bookmaker."""
        if not isinstance(tournament_ids, str):
            ids = [str(t) for t in tournament_ids]
            if not 1 <= len(ids) <= 5:
                raise ValueError("odds-by-tournaments takes 1 to 5 tournament IDs per call")
            tournament_ids = ",".join(ids)
        return self.get("/odds-by-tournaments", tournamentIds=tournament_ids, bookmaker=bookmaker, **params)
