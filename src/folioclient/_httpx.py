from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import logging
import os
import threading
import time
import weakref
import httpx2

from dataclasses import dataclass
from dateutil.parser import isoparse
from http import HTTPStatus
from typing import TYPE_CHECKING, NamedTuple, Optional

try:  # pragma: no cover - depends on the installed httpx2 internals
    from httpx2._multipart import MultipartStream as _MultipartStream
except ImportError:  # pragma: no cover
    # If httpx2 moves this, _request_is_replayable degrades to treating multipart as
    # non-replayable, which costs a retry rather than corrupting a request body.
    _MultipartStream = None

if TYPE_CHECKING:  # pragma: no cover
    from collections.abc import AsyncGenerator, Generator
    import ssl

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class FolioConnectionParameters:
    """Parameters required to connect to a FOLIO instance.

    Attributes:
        gateway_url (str): The base URL of the FOLIO gateway.
        tenant_id (str): The tenant ID for the FOLIO instance.
        username (str): The username for authentication.
        password (str): The password for authentication.
        ssl_verify (bool): Whether to verify SSL certificates.
        timeout (httpx2.Timeout | None): Configured timeout object for HTTP requests,
            or None for unlimited timeout (default behavior)
        retry_forbidden (bool): Whether FolioAuth replays a request once after a 403. The
            default is True because many FOLIO platform versions report transient backend
            errors as 403. Set False for platforms that pass real error statuses through.
    """

    gateway_url: str
    tenant_id: str
    username: str
    password: str
    ssl_verify: bool | ssl.SSLContext
    timeout: httpx2.Timeout
    retry_forbidden: bool = True


class FolioAuth(httpx2.Auth):
    """Custom authentication class to support FOLIO authentication tokens and RTR

    This class supports both Okapi and Eureka-based FOLIO systems.
    Works with both synchronous and asynchronous httpx2 clients.
    """

    _UNREPLAYABLE_401_MESSAGE = (
        "Refreshed the token after a 401, but this request's body is a consumed stream"
        " and cannot be replayed; returning the 401 to the caller. Later requests will"
        " use the new token."
    )
    _UNREPLAYABLE_403_MESSAGE = (
        "Received 403 Forbidden, but this request's body is a consumed stream and cannot"
        " be replayed; returning the 403 to the caller."
    )

    class _Token(NamedTuple):
        auth_token: Optional[str]
        refresh_token: Optional[str]
        expires_at: Optional[datetime]
        refresh_token_expires_at: Optional[datetime]
        cookies: Optional[httpx2.Cookies]

    def __init__(self, params: FolioConnectionParameters):
        self._params = params
        self._tenant_id = params.tenant_id
        self._base_headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

        # Serializes the *synchronous* paths. NOTE: this lock is deliberately held
        # across network I/O (see sync_auth_flow and FolioClient.login), which is fine
        # for worker threads but means it must never be awaited on by an event loop.
        # That is why _get_async_lock does not use it. See _get_async_lock.
        #
        # WHY RLock WHEN NOTHING NESTS? Nothing does, and nothing should: every holder
        # calls only _do_sync_auth, which builds a bare httpx2.Client with no auth
        # attached and so cannot re-enter this flow, and every `yield request` sits
        # outside the locked region so no caller-supplied code (event hooks, custom
        # transports) runs while it is held. The reentrancy is purely a safety net.
        # Because the lock spans network I/O with a possibly unlimited timeout, an
        # accidental nested acquire under a plain threading.Lock would hang the user's
        # process outright; under RLock it degrades to a redundant login instead.
        #
        # That net must not become cover for real nesting, so the invariant is enforced
        # in tests rather than by the primitive: see
        # test_sync_lock_is_never_acquired_reentrantly. If you add code inside a locked
        # region, do not let it touch folio_auth_token / access_token -- those acquire
        # this lock, and that test will fail.
        self._lock: threading.RLock = threading.RLock()

        # One asyncio.Lock per event loop, keyed weakly so that entries disappear when
        # a loop is garbage collected (a long-lived client used across many
        # asyncio.run() calls must not accumulate locks). See _get_async_lock.
        self._async_locks: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock]" = (
            weakref.WeakKeyDictionary()
        )
        # Guards _async_locks only. Separate from _lock on purpose: this one is held
        # for a dictionary lookup and nothing else, so acquiring it from the event
        # loop thread cannot stall the loop.
        self._async_locks_guard: threading.Lock = threading.Lock()

        # Locks must exist before the first authentication: _do_sync_auth does not take
        # them, but the token properties it feeds do.
        self._token: FolioAuth._Token = self._do_sync_auth()

    def _get_async_lock(self) -> asyncio.Lock:
        """Return the asyncio.Lock for the currently running event loop.

        Must be called from inside a coroutine; asyncio.get_running_loop() raises
        RuntimeError otherwise.

        WHY NOT JUST USE self._lock (threading.RLock)?
            An RLock is reentrant *per thread*. All coroutines on one event loop share
            a thread, so when coroutine A holds it across an `await`, coroutine B
            acquires it too -- reentrantly, immediately, successfully. It provides zero
            mutual exclusion between coroutines: 10 concurrent flows produced 10
            logins in testing.

        WHY NOT A PLAIN threading.Lock?
            That does exclude, by blocking the calling *thread*. On an event loop that
            thread is the loop, so it can never resume the coroutine holding the lock:
            a hard deadlock. Verified -- it hangs. No threading primitive is usable
            here; the lock must suspend the coroutine, not the thread.

        WHY ONE LOCK PER LOOP RATHER THAN ONE CACHED LOCK?
            asyncio.Lock binds itself to a loop the first time it actually has to wait
            (see _LoopBoundMixin._get_loop) and then raises "is bound to a different
            event loop" if reused elsewhere. Crucially it binds only on the *contended*
            path -- an uncontended acquire returns before _get_loop() is reached -- so a
            single cached lock passes every light test and then fails once real
            concurrency arrives.

            The binding is also permanent, which makes even strictly *sequential* reuse
            fail. One cached lock breaks when a single client is reused across two
            asyncio.run() calls: verified to raise "is bound to a different event loop"
            on the second run. That is easy to reach by accident -- a script calling
            asyncio.run() twice, a module- or session-scoped client fixture under
            pytest-asyncio (which builds a fresh loop per test), or a re-run notebook
            cell -- and it surfaces only under contention, i.e. in production rather
            than in tests. test_async_lock_survives_sequential_event_loops covers it.

            Rebuilding one cached lock on loop change fixes that but is worse overall:
            with two live loops they replace each other's lock continuously (measured:
            39 rebuilds and 16 distinct lock objects per loop), destroying exclusion
            *within* each loop as well as between them. Keying by loop costs about two
            more lines than either and is correct for both cases.

            Note that N separate FolioAuth instances across N loops is always fine --
            each owns its own lock. The constraint only ever applied to sharing one
            instance, and keying by loop removes it.

        RESIDUAL GAP, ACCEPTED DELIBERATELY:
            The sync path uses _lock and each loop uses its own asyncio.Lock, so these
            are mutually unaware. Two event loops, or one loop plus sync worker
            threads, can therefore each perform one login concurrently. That is
            bounded and benign: assigning self._token is a single attribute store, so
            no reader ever observes a torn value, and the worst outcome is a redundant
            login or discarding a marginally newer token. Closing the gap would mean
            holding a cross-thread lock across an `await`, i.e. reintroducing the
            deadlock above.
        """
        loop = asyncio.get_running_loop()
        with self._async_locks_guard:
            lock = self._async_locks.get(loop)
            if lock is None:
                lock = asyncio.Lock()
                self._async_locks[loop] = lock
            return lock

    @property
    def tenant_id(self) -> str:
        return self._tenant_id

    @tenant_id.setter
    def tenant_id(self, value: str):
        if value != self._tenant_id:
            logger.debug("Switching tenant_id from %s to %s", self._tenant_id, value)
            self._tenant_id = value

    def reset_tenant_id(self):
        self.tenant_id = self._params.tenant_id

    def sync_auth_flow(
        self, request: httpx2.Request
    ) -> "Generator[httpx2.Request, httpx2.Response, None]":
        """Synchronous authentication flow for httpx2.Client"""
        token_used = self._ensure_sync_token()
        self._set_auth_cookies_on_request(request, token_used)

        # Set tenant header if not already present (allows per-request override)
        if "x-okapi-tenant" not in request.headers:
            request.headers["x-okapi-tenant"] = self.tenant_id

        response = yield request

        if response.status_code == HTTPStatus.UNAUTHORIZED:
            # Refresh before considering the retry. The server rejected this token, and
            # that is true whether or not we can replay this particular request, so
            # returning early without refreshing would leave every later request using
            # a token we already know is rejected.
            with self._lock:
                token_used = self._reauthenticate_sync(token_used)

            if not self._request_is_replayable(request):
                logger.warning(self._UNREPLAYABLE_401_MESSAGE)
                return

            self._set_auth_cookies_on_request(request, token_used)
            retry_response = yield request

            # If still unauthorized after fresh auth, something is seriously wrong
            if retry_response.status_code == HTTPStatus.UNAUTHORIZED:
                # Ensure response body is available to callers inspecting exception.response.text
                retry_response.read()
                raise httpx2.HTTPStatusError(
                    "Authentication failed after token refresh."
                    " Check credentials and authorization.",
                    request=request,
                    response=retry_response,
                )

        elif response.status_code == HTTPStatus.FORBIDDEN:
            if not self._params.retry_forbidden:
                return  # replay disabled for this client: the 403 goes back to the caller
            if not self._request_is_replayable(request):
                logger.warning(self._UNREPLAYABLE_403_MESSAGE)
                return
            delay = self._forbidden_retry_delay()
            logger.debug("Received unexpected 403 Forbidden. Retrying once after %.3gs.", delay)
            if delay:
                time.sleep(delay)
            retry_response = yield request
            if retry_response.status_code == HTTPStatus.FORBIDDEN:
                # Ensure response body is available to callers inspecting exception.response.text
                retry_response.read()
                retry_response.raise_for_status()  # Raise 403 if still forbidden after retry

    async def async_auth_flow(
        self, request: httpx2.Request
    ) -> "AsyncGenerator[httpx2.Request, httpx2.Response]":
        """Asynchronous authentication flow for httpx2.AsyncClient"""
        token_used = await self._ensure_async_token()
        self._set_auth_cookies_on_request(request, token_used)

        # Set tenant header if not already present (allows per-request override)
        if "x-okapi-tenant" not in request.headers:
            request.headers["x-okapi-tenant"] = self.tenant_id

        response = yield request

        if response.status_code == HTTPStatus.UNAUTHORIZED:
            # Refresh before considering the retry -- see sync_auth_flow for why.
            async with self._get_async_lock():
                token_used = await self._reauthenticate_async(token_used)

            if not self._request_is_replayable(request):
                logger.warning(self._UNREPLAYABLE_401_MESSAGE)
                return

            self._set_auth_cookies_on_request(request, token_used)
            retry_response = yield request

            # If still unauthorized after fresh auth, something is seriously wrong
            if retry_response.status_code == HTTPStatus.UNAUTHORIZED:
                # Ensure response body is available to callers inspecting exception.response.text
                await retry_response.aread()
                raise httpx2.HTTPStatusError(
                    "Authentication failed after token refresh."
                    " Check credentials and authorization.",
                    request=request,
                    response=retry_response,
                )

        elif response.status_code == HTTPStatus.FORBIDDEN:
            if not self._params.retry_forbidden:
                return  # replay disabled for this client: the 403 goes back to the caller
            if not self._request_is_replayable(request):
                logger.warning(self._UNREPLAYABLE_403_MESSAGE)
                return
            delay = self._forbidden_retry_delay()
            logger.debug("Received unexpected 403 Forbidden. Retrying once after %.3gs.", delay)
            if delay:
                await asyncio.sleep(delay)
            retry_response = yield request
            if retry_response.status_code == HTTPStatus.FORBIDDEN:
                # Ensure response body is available to callers inspecting exception.response.text
                await retry_response.aread()
                retry_response.raise_for_status()  # Raise 403 if still forbidden after retry

    def _do_sync_auth(self) -> _Token:
        """Synchronous authentication with the FOLIO system."""
        auth_url = f"{self._params.gateway_url}/authn/login-with-expiry"
        headers = {
            "x-okapi-tenant": self._params.tenant_id,
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        auth_data = {"username": self._params.username, "password": self._params.password}

        with httpx2.Client(timeout=self._params.timeout, verify=self._params.ssl_verify) as client:
            logger.debug("Authenticating synchronously with URL: %s", auth_url)
            response = client.post(auth_url, json=auth_data, headers=headers)
            response.raise_for_status()
            return self._token_from_response(response)

    async def _do_async_auth(self) -> _Token:
        """Asynchronous authentication with the FOLIO system."""
        auth_url = f"{self._params.gateway_url}/authn/login-with-expiry"
        headers = {
            "x-okapi-tenant": self._params.tenant_id,
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        auth_data = {"username": self._params.username, "password": self._params.password}

        async with httpx2.AsyncClient(
            timeout=self._params.timeout, verify=self._params.ssl_verify
        ) as client:
            logger.debug("Authenticating asynchronously with URL: %s", auth_url)
            response = await client.post(auth_url, json=auth_data, headers=headers)
            response.raise_for_status()
            return self._token_from_response(response)

    @classmethod
    def _token_from_response(cls, response: httpx2.Response) -> _Token:
        """Build a _Token from an /authn/login-with-expiry response.

        Shared by the sync and async auth methods so that the response parsing --
        including the expiration handling in _parse_expiration -- exists in exactly
        one place.
        """
        token = response.cookies.get("folioAccessToken")
        if not token:
            raise ValueError("Authentication failed: No token received.")

        payload = response.json()
        return cls._Token(
            auth_token=token,
            refresh_token=response.cookies.get("folioRefreshToken"),
            expires_at=cls._parse_expiration(payload.get("accessTokenExpiration")),
            refresh_token_expires_at=cls._parse_expiration(payload.get("refreshTokenExpiration")),
            cookies=response.cookies,
        )

    @staticmethod
    def _parse_expiration(value: Optional[str]) -> Optional[datetime]:
        """Parse a FOLIO token expiration timestamp into an aware UTC datetime.

        CARE POINT: this must not use datetime.fromisoformat. FOLIO emits ISO-8601 with
        a trailing 'Z' (verified against live Okapi and Eureka instances, e.g.
        '2026-08-07T18:13:36Z'), and fromisoformat cannot parse a 'Z' suffix before
        Python 3.11. Since this package supports 3.10, fromisoformat raised ValueError
        during authentication and made the client unusable there entirely. isoparse
        handles 'Z' and offsets written without a colon on every supported version.

        A value with no UTC offset is coerced to UTC so that comparisons in
        _token_is_expiring never mix naive and aware datetimes (which would raise
        TypeError on every request).

        An unparseable value degrades to None rather than raising: losing the proactive
        expiry check is far better than failing authentication outright.
        """
        if not value:
            return None
        try:
            parsed = isoparse(value)
        except (ValueError, OverflowError, TypeError):
            logger.warning(
                "Could not parse token expiration %r; proactive refresh disabled for this token.",
                value,
            )
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed

    def _set_auth_cookies_on_request(
        self, request: httpx2.Request, token: Optional[_Token] = None
    ) -> None:
        """Set authentication cookies on request, overriding any existing FOLIO auth cookies

        Args:
            request: The request to set cookies on.
            token: The token whose cookies to apply. The auth flows pass the exact token
                they validated, so that a concurrent refresh on another thread or loop
                cannot substitute a different one between the check and this call.
                Defaults to the current token.
        """
        if token is None:
            token = self._token
        existing_cookie_header = request.headers.get("Cookie", "")

        # Parse existing cookies and filter out FOLIO auth cookies
        existing_cookies = self._parse_existing_cookies(existing_cookie_header)

        # Add our authentication cookies
        auth_cookies = {}
        if token and token.cookies:
            for name, value in token.cookies.items():
                auth_cookies[name] = value

        # Combine all cookies
        all_cookies = {**existing_cookies, **auth_cookies}

        # Set the combined cookie header
        if all_cookies:
            cookie_pairs = [f"{name}={value}" for name, value in all_cookies.items()]
            request.headers["Cookie"] = "; ".join(cookie_pairs)
        elif existing_cookie_header:
            # If we only had FOLIO cookies and removed them, clear the header
            request.headers.pop("Cookie", None)

    @staticmethod
    def _parse_existing_cookies(existing_cookie_header):
        existing_cookies = {}
        if existing_cookie_header:
            for cookie_pair in existing_cookie_header.split("; "):
                if "=" in cookie_pair:
                    name, value = cookie_pair.split("=", 1)
                    # Skip FOLIO auth cookies - we'll override them
                    if name not in ("folioAccessToken", "folioRefreshToken"):
                        existing_cookies[name] = value
        return existing_cookies

    def _token_is_expiring(self) -> bool:
        """Returns true if token is within 60 seconds of expiration.

        This is a proactive optimization only: it saves a wasted round trip when the
        token has already aged out, which is the common case in long-running jobs.

        It is deliberately NOT the test used to decide whether to refresh after a 401.
        The server rejecting a token is authoritative, and a token can be rejected
        while still looking valid here -- clock skew, Keycloak key rotation, session
        revocation, or a module with a stale JWKS cache. See _reauthenticate_sync.
        """
        return (
            not self._token
            or not self._token.expires_at
            or (datetime.now(tz=timezone.utc) + timedelta(seconds=60)) >= self._token.expires_at
        )

    @staticmethod
    def _request_is_replayable(request: httpx2.Request) -> bool:
        """Return True if this request's body can safely be sent a second time.

        Retrying means yielding the same httpx2.Request again, which re-iterates
        request.stream. Whether that is safe depends on which stream httpx2 chose:

        - bytes / json / form data -> ByteStream, and httpx2 sets request._content.
          The body lives in memory, so re-iteration replays it. Safe.
        - multipart (files=) -> MultipartStream, and _content is NOT set. It is still
          replayable, because FileField.render_data seeks each file back to 0 on every
          render; two sends produce byte-identical bodies. Testing `_content` alone
          therefore misclassifies every file upload as non-replayable and silently
          drops its retry -- which matters most for uploads, where a masked transient
          403 is exactly what we want to recover from.
        - a generator or file object -> IteratorByteStream, consumed by the first send.
          Generators raise StreamConsumed on replay (loud). File objects are worse:
          .read() at EOF yields b"", so the retry silently becomes a zero-length
          POST/PUT that the caller believes carried a full body.

        CARE POINT: this is written as an allowlist on purpose. If an httpx2 internal
        changes and we get it wrong, the failure is "we skip a retry we could have
        done" (harmless) rather than "we send a truncated body" (data loss). Do not
        invert it into a denylist on IteratorByteStream for brevity.
        """
        if hasattr(request, "_content"):
            return True
        return _MultipartStream is not None and isinstance(request.stream, _MultipartStream)

    @staticmethod
    def _forbidden_retry_delay() -> float:
        """Seconds to wait before replaying a request that came back 403.

        WHY REPLAY AT ALL? In FOLIO Eureka each module's sidecar authorizes the
        request by asking Keycloak for a permission decision. Before sidecar v4.1.0
        (MODSIDECAR-192) any unexpected Keycloak response, such as a 5xx, was turned
        into a 403, and a failure to reach Keycloak at all (timeout, connection
        error) still is. So on those platform versions a 403 can be a *masked
        transient* failure of the authorization check rather than a real permission
        denial. An immediate replay is poorly matched to that: the condition has
        rarely cleared microseconds later.

        WHY KEEP THE WAIT SHORT? A genuine permission denial cannot be distinguished
        from a masked transient on those versions, so it pays this delay too. Heavier
        recovery is up to the caller's RetryPolicy, which only sees real 5xx responses.

        Tunable via FOLIOCLIENT_FORBIDDEN_RETRY_DELAY (seconds; 0 replays immediately).
        Newer sidecars pass an unexpected Keycloak status through instead of a 403, so
        there the replay mostly delays a genuine denial (a failure to reach Keycloak
        is still reported as 403); turn it off per client with
        ``FolioClient(..., retry_forbidden=False)``.
        """
        raw = os.environ.get("FOLIOCLIENT_FORBIDDEN_RETRY_DELAY", "1.0")
        try:
            return max(0.0, float(raw))
        except ValueError:
            logger.warning("Invalid FOLIOCLIENT_FORBIDDEN_RETRY_DELAY %r; using 1.0 seconds.", raw)
            return 1.0

    def _require_token(self) -> _Token:
        """Return the current token, failing loudly if there somehow is none."""
        if not self._token:  # pragma: no cover - auth returns a token or raises
            raise ValueError("Authentication failed: No token available.")
        return self._token

    def _ensure_sync_token(self) -> _Token:
        """Return the token to use, authenticating first if it is expiring."""
        with self._lock:
            if self._token_is_expiring():
                self._token = self._do_sync_auth()
            return self._require_token()

    async def _ensure_async_token(self) -> _Token:
        """Return the token to use, authenticating first if it is expiring."""
        async with self._get_async_lock():
            if self._token_is_expiring():
                self._token = await self._do_async_auth()
            return self._require_token()

    def _reauthenticate_sync(self, token_used: _Token) -> _Token:
        """Re-authenticate after a 401 unless another caller already replaced our token.

        Caller must hold self._lock.

        A 401 means the server rejected the token we actually sent, so we always
        refresh -- expiry is not a sufficient test (see _token_is_expiring). The one
        exception is that another thread may have replaced the token while our request
        was in flight, in which case retrying with the newer token is enough and a
        second login would be wasted. Comparing identity rather than expiry gives us
        that de-duplication without ever suppressing a genuinely needed refresh.
        """
        if self._token is token_used:
            logger.debug("Received 401 Unauthorized, re-authenticating")
            self._token = self._do_sync_auth()
        else:
            logger.debug(
                "Received 401 Unauthorized; token was already replaced concurrently,"
                " retrying with the newer token"
            )
        return self._require_token()

    async def _reauthenticate_async(self, token_used: _Token) -> _Token:
        """Re-authenticate after a 401 unless another caller already replaced our token.

        Caller must hold the loop's async lock. See _reauthenticate_sync for rationale.
        """
        if self._token is token_used:
            logger.debug("Received 401 Unauthorized, re-authenticating")
            self._token = await self._do_async_auth()
        else:
            logger.debug(
                "Received 401 Unauthorized; token was already replaced concurrently,"
                " retrying with the newer token"
            )
        return self._require_token()

    @property
    def folio_auth_token(self):
        """Property that returns a currently valid FOLIO auth token"""
        return self._ensure_sync_token().auth_token

    @property
    def folio_refresh_token(self):
        """Property that returns the currently valid FOLIO refresh token"""
        return self._ensure_sync_token().refresh_token
