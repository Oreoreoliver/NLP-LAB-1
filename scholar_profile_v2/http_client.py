from __future__ import annotations

import json
import random
import threading
import time
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import requests

from .config import HostPolicy, PipelineConfig
from .openalex_limits import check_openalex
from .store import StateStore
from .utils import stable_hash


class HttpError(RuntimeError):
    def __init__(self, message: str, status: int | None = None, url: str | None = None):
        super().__init__(message)
        self.status = status
        self.url = url


class _RetryRequest(RuntimeError):
    def __init__(self, delay: float):
        super().__init__(f"Retry request after {delay:.1f}s")
        self.delay = delay


@dataclass(slots=True)
class CachedResponse:
    url: str
    status: int
    headers: dict[str, str]
    body: bytes
    from_cache: bool
    stale: bool = False
    fetched_at: float | None = None

    @property
    def text(self) -> str:
        encoding = "utf-8"
        content_type = self.headers.get("content-type", "")
        if "charset=" in content_type:
            encoding = content_type.rsplit("charset=", 1)[-1].split(";", 1)[0].strip()
        try:
            return self.body.decode(encoding, errors="replace")
        except LookupError:
            return self.body.decode("utf-8", errors="replace")

    def json(self) -> Any:
        return json.loads(self.text)


class HostGate:
    def __init__(self, policy: HostPolicy):
        self.semaphore = threading.BoundedSemaphore(policy.concurrency)
        self.minimum_interval = 1.0 / policy.requests_per_second if policy.requests_per_second else 0.0
        self._time_lock = threading.Lock()
        self._next_request_at = 0.0

    def __enter__(self) -> "HostGate":
        self.semaphore.acquire()
        with self._time_lock:
            now = time.monotonic()
            delay = max(0.0, self._next_request_at - now)
            if delay:
                time.sleep(delay)
            self._next_request_at = max(now, self._next_request_at) + self.minimum_interval
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        self.semaphore.release()


class CachedHttpClient:
    """Shared cached client with explicit per-host concurrency and pacing."""

    def __init__(self, config: PipelineConfig, store: StateStore):
        self.config = config
        self.store = store
        self._local = threading.local()
        self._gate_lock = threading.Lock()
        self._gates: dict[str, HostGate] = {}

    def _session(self) -> requests.Session:
        session = getattr(self._local, "session", None)
        if session is None:
            session = requests.Session()
            session.headers.update({"User-Agent": self.config.user_agent})
            self._local.session = session
        return session

    def _gate(self, host: str) -> HostGate:
        host = host.casefold()
        with self._gate_lock:
            if host not in self._gates:
                policy = self.config.host_policies.get(host, self.config.host_policies["default"])
                self._gates[host] = HostGate(policy)
            return self._gates[host]

    def _policy(self, host: str) -> HostPolicy:
        return self.config.host_policies.get(host.casefold(), self.config.host_policies["default"])

    @staticmethod
    def _redact_url(url: str) -> str:
        try:
            parts = urlsplit(url)
            sensitive = {"api_key", "apikey", "key", "token", "access_token", "email", "mailto"}
            query = urlencode(
                [(key, "REDACTED" if key.casefold() in sensitive else value) for key, value in parse_qsl(parts.query)]
            )
            return urlunsplit((parts.scheme, parts.netloc, parts.path, query, parts.fragment))
        except ValueError:
            return "<invalid-url>"

    @staticmethod
    def _retry_after(headers: dict[str, str], attempt: int) -> float:
        value = headers.get("Retry-After") or headers.get("retry-after")
        if value:
            try:
                return min(120.0, max(0.0, float(value)))
            except ValueError:
                try:
                    return min(120.0, max(0.0, parsedate_to_datetime(value).timestamp() - time.time()))
                except (TypeError, ValueError, OverflowError):
                    pass
        return min(60.0, (2 ** attempt) + random.random())

    def get(
        self,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        ttl_seconds: int | None = None,
        allow_stale_on_error: bool = True,
        max_bytes: int = 30 * 1024 * 1024,
    ) -> CachedResponse:
        params = {key: value for key, value in (params or {}).items() if value is not None}
        host = urlsplit(url).hostname or "default"
        # OpenAlex public records are identical across keys. Keep pre-key cache hits
        # while preserving every query parameter that affects the result.
        public_data = host == "api.openalex.org" and urlsplit(url).path.lstrip("/").partition("/")[0] in {
            "authors", "works", "institutions"
        }
        encoded = urlencode(sorted((str(key), str(value)) for key, value in params.items()
                                   if not (public_data and key == "api_key")))
        cache_key = stable_hash({"method": "GET", "url": url, "query": encoded})
        cached = self.store.get_http(cache_key)
        if cached:
            return CachedResponse(from_cache=True, **cached)

        stale = self.store.get_http(cache_key, allow_stale=True)
        ttl = self.config.cache_ttl_seconds if ttl_seconds is None else ttl_seconds
        last_error: Exception | None = None

        for attempt in range(self.config.request_retries + 1):
            try:
                policy = self._policy(host)
                with self._gate(host), self.store.host_slot(
                    host.casefold(),
                    policy.concurrency,
                    policy.requests_per_second,
                    lease_seconds=max(180, self.config.request_timeout_seconds * 3),
                ):
                    response = self._session().get(url, params=params, headers=headers, timeout=self.config.request_timeout_seconds, stream=True)
                    if host == "api.openalex.org" and response.status_code in {401, 429}:
                        try:
                            payload = response.json()
                        except ValueError:
                            payload = None
                        finally:
                            response.close()
                        check_openalex(response.status_code, response.headers, payload,
                                       last_attempt=attempt == self.config.request_retries)
                    if response.status_code in {429, 500, 502, 503, 504}:
                        if attempt < self.config.request_retries:
                            delay = self._retry_after(dict(response.headers), attempt)
                            response.close()
                            raise _RetryRequest(delay)
                    if response.status_code >= 400:
                        response.close()
                        raise HttpError(
                            f"HTTP {response.status_code} for {self._redact_url(response.url)}",
                            status=response.status_code,
                            url=self._redact_url(response.url),
                        )
                    chunks: list[bytes] = []
                    size = 0
                    for chunk in response.iter_content(chunk_size=64 * 1024):
                        if not chunk:
                            continue
                        size += len(chunk)
                        if size > max_bytes:
                            raise HttpError(f"Response exceeds {max_bytes} bytes", url=self._redact_url(response.url))
                        chunks.append(chunk)
                    body = b"".join(chunks)
                    response_headers = {key.casefold(): value for key, value in response.headers.items()}
                    fetched_at = time.time()
                    self.store.put_http(
                        cache_key,
                        self._redact_url(response.url),
                        response.status_code,
                        response_headers,
                        body,
                        ttl,
                        fetched_at=fetched_at,
                    )
                    return CachedResponse(
                        url=self._redact_url(response.url),
                        status=response.status_code,
                        headers=response_headers,
                        body=body,
                        from_cache=False,
                        fetched_at=fetched_at,
                    )
            except _RetryRequest as retry:
                last_error = retry
                time.sleep(retry.delay)
            except (requests.RequestException, HttpError) as error:
                last_error = error
                if attempt < self.config.request_retries:
                    time.sleep(self._retry_after({}, attempt))

        if stale and allow_stale_on_error:
            return CachedResponse(from_cache=True, **stale)
        if isinstance(last_error, HttpError):
            raise last_error
        # requests exceptions may embed the complete query (including api_key).
        safe_url = self._redact_url(url)
        raise HttpError(f"Request failed for {safe_url}: {type(last_error).__name__}", url=safe_url) from None

    def get_json(self, url: str, **kwargs: Any) -> Any:
        response = self.get(url, **kwargs)
        try:
            return response.json()
        except json.JSONDecodeError as error:
            raise HttpError(f"Invalid JSON from {response.url}: {error}", url=response.url) from error
