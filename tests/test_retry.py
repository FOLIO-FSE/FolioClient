"""Tests for the retry policy and retry_transient decorator."""

from unittest.mock import patch

import httpx2
import pytest

from folioclient.exceptions import (
    FolioConnectionError,
    FolioNetworkError,
    FolioProtocolError,
    FolioSystemUnavailableError,
    FolioTimeoutError,
)
from folioclient.retry import (
    RetryPolicy,
    _retry_after,
    is_transient,
    retry_if_idempotent,
    retry_transient,
)


def _status_error(code, headers=None):
    request = httpx2.Request("GET", "https://a")
    response = httpx2.Response(code, request=request, headers=headers)
    return httpx2.HTTPStatusError(str(code), request=request, response=response)


class Flaky:
    """Fails with the given exceptions in order, then returns 'ok'."""

    def __init__(self, *errors, policy=None):
        self.errors = list(errors)
        self.calls = 0
        if policy is not None:
            self._retry_policy = policy

    @retry_transient
    def get(self):
        self.calls += 1
        if self.errors:
            raise self.errors.pop(0)
        return "ok"

    @retry_transient
    async def aget(self):
        self.calls += 1
        if self.errors:
            raise self.errors.pop(0)
        return "ok"


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    import os

    for key in list(os.environ):
        if key.startswith("FOLIOCLIENT_"):
            monkeypatch.delenv(key)


@pytest.mark.parametrize("code", [429, 502, 503, 504])
def test_transient_status_codes(code):
    assert is_transient(_status_error(code))


@pytest.mark.parametrize("code", [400, 401, 403, 404, 500])
def test_non_transient_status_codes(code):
    assert not is_transient(_status_error(code))


@pytest.mark.parametrize(
    "exc",
    [httpx2.ConnectError("x"), httpx2.ReadTimeout("x"), httpx2.RemoteProtocolError("x")],
)
def test_transient_transport_errors(exc):
    assert is_transient(exc)


@pytest.mark.parametrize(
    "cls", [FolioSystemUnavailableError, FolioNetworkError, FolioProtocolError, FolioTimeoutError]
)
def test_translated_connection_errors_are_transient(cls):
    """folio_errors converts httpx2 errors before the retry decorator sees them."""
    assert is_transient(cls("x", request=httpx2.Request("GET", "https://a")))


def test_generic_folio_connection_error_is_not_transient():
    assert not is_transient(FolioConnectionError("x", request=httpx2.Request("GET", "https://a")))


def test_non_transient_other_exceptions():
    assert not is_transient(ValueError("x"))


def test_default_policy_does_not_retry():
    obj = Flaky(httpx2.ConnectError("x"))
    with pytest.raises(httpx2.ConnectError):
        obj.get()
    assert obj.calls == 1


@patch("time.sleep")
def test_backoff_sequence(sleep):
    policy = RetryPolicy(jitter=0, max_retries=3, initial_delay=10, factor=3)
    obj = Flaky(_status_error(502), _status_error(503), _status_error(504), policy=policy)
    assert obj.get() == "ok"
    assert [c.args[0] for c in sleep.call_args_list] == [10, 30, 90]


@patch("time.sleep")
def test_max_wait_caps_delay(sleep):
    policy = RetryPolicy(jitter=0, max_retries=3, initial_delay=10, factor=3, max_wait=40)
    obj = Flaky(_status_error(502), _status_error(502), _status_error(502), policy=policy)
    obj.get()
    assert [c.args[0] for c in sleep.call_args_list] == [10, 30, 40]


@patch("time.sleep")
def test_gives_up_and_reraises_original(sleep):
    policy = RetryPolicy(jitter=0, max_retries=1, initial_delay=1)
    obj = Flaky(_status_error(502), _status_error(502), policy=policy)
    with pytest.raises(httpx2.HTTPStatusError):
        obj.get()
    assert obj.calls == 2


@patch("time.sleep")
def test_non_transient_not_retried(sleep):
    obj = Flaky(_status_error(500), policy=RetryPolicy(jitter=0, max_retries=3))
    with pytest.raises(httpx2.HTTPStatusError):
        obj.get()
    assert obj.calls == 1
    sleep.assert_not_called()


@patch("time.sleep")
def test_retry_after_header_is_honored(sleep):
    policy = RetryPolicy(jitter=0, max_retries=1, initial_delay=1, factor=2)
    obj = Flaky(_status_error(429, {"Retry-After": "7"}), policy=policy)
    obj.get()
    assert sleep.call_args[0][0] == 7


@patch("time.sleep")
def test_retry_after_is_capped_by_max_wait(sleep):
    policy = RetryPolicy(jitter=0, max_retries=1, initial_delay=1, max_wait=5)
    obj = Flaky(_status_error(429, {"Retry-After": "600"}), policy=policy)
    obj.get()
    assert sleep.call_args[0][0] == 5


@patch("time.sleep")
def test_policy_is_read_at_call_time_from_env(sleep, monkeypatch):
    obj = Flaky(_status_error(502))  # no _retry_policy attribute -> from_env()
    monkeypatch.setenv("FOLIOCLIENT_MAX_SERVER_ERROR_RETRIES", "1")
    monkeypatch.setenv("FOLIOCLIENT_SERVER_ERROR_RETRY_JITTER", "0")
    monkeypatch.setenv("FOLIOCLIENT_SERVER_ERROR_RETRY_DELAY", "2")
    assert obj.get() == "ok"
    assert sleep.call_args[0][0] == 2


@patch("time.sleep")
def test_per_instance_policies_are_independent(sleep):
    a = Flaky(_status_error(502), policy=RetryPolicy(jitter=0, max_retries=1, initial_delay=1))
    b = Flaky(_status_error(502), policy=RetryPolicy(jitter=0, max_retries=0))
    assert a.get() == "ok"
    with pytest.raises(httpx2.HTTPStatusError):
        b.get()


@pytest.mark.asyncio
async def test_async_retries_with_backoff():
    policy = RetryPolicy(jitter=0, max_retries=2, initial_delay=0.001, factor=1)
    obj = Flaky(httpx2.ConnectError("x"), _status_error(503), policy=policy)
    assert await obj.aget() == "ok"
    assert obj.calls == 3


@pytest.mark.asyncio
async def test_async_default_does_not_retry():
    obj = Flaky(httpx2.ConnectError("x"), policy=RetryPolicy())
    with pytest.raises(httpx2.ConnectError):
        await obj.aget()


def test_from_env_parses_values(monkeypatch):
    monkeypatch.setenv("FOLIOCLIENT_MAX_SERVER_ERROR_RETRIES", "4")
    monkeypatch.setenv("FOLIOCLIENT_SERVER_ERROR_RETRY_DELAY", "2")
    monkeypatch.setenv("FOLIOCLIENT_SERVER_ERROR_RETRY_FACTOR", "5")
    monkeypatch.setenv("FOLIOCLIENT_SERVER_ERROR_MAX_WAIT", "60")
    assert RetryPolicy.from_env() == RetryPolicy(4, 2.0, 5.0, 60.0)


@pytest.mark.parametrize("value", ["unlimited", "inf", "NONE"])
def test_from_env_unlimited_max_wait(monkeypatch, value):
    monkeypatch.setenv("FOLIOCLIENT_SERVER_ERROR_MAX_WAIT", value)
    assert RetryPolicy.from_env().max_wait == float("inf")


@pytest.mark.parametrize(
    "name",
    [
        "FOLIOCLIENT_MAX_AUTH_ERROR_RETRIES",
        "FOLIOCLIENT_AUTH_ERROR_RETRY_DELAY",
        "FOLIOCLIENT_AUTH_ERROR_RETRY_FACTOR",
        "FOLIOCLIENT_AUTH_ERROR_MAX_WAIT",
        "SERVER_ERROR_RETRIES_MAX",
        "SERVER_ERROR_RETRY_DELAY",
        "SERVER_ERROR_RETRY_FACTOR",
        "AUTH_ERROR_RETRIES_MAX",
        "AUTH_ERROR_RETRY_DELAY",
        "AUTH_ERROR_RETRY_FACTOR",
    ],
)
def test_removed_env_vars_warn(monkeypatch, name):
    monkeypatch.setenv(name, "3")
    with pytest.warns(DeprecationWarning, match=name):
        policy = RetryPolicy.from_env()
    assert policy == RetryPolicy()  # and they really are ignored


def test_current_env_vars_do_not_warn(monkeypatch):
    import warnings

    monkeypatch.setenv("FOLIOCLIENT_MAX_SERVER_ERROR_RETRIES", "2")
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        RetryPolicy.from_env()


def test_defaults():
    policy = RetryPolicy()
    assert policy == RetryPolicy(
        max_retries=0, initial_delay=5.0, factor=3.0, max_wait=300.0, jitter=0.25
    )
    assert RetryPolicy.from_env() == policy


@patch("time.sleep")
def test_jitter_lengthens_each_wait_within_bounds(sleep):
    policy = RetryPolicy(max_retries=3, initial_delay=10, factor=3, jitter=0.5)
    obj = Flaky(_status_error(502), _status_error(502), _status_error(502), policy=policy)
    obj.get()
    waits = [c.args[0] for c in sleep.call_args_list]
    for wait, base in zip(waits, [10, 30, 90], strict=True):
        assert base <= wait <= base * 1.5


@patch("time.sleep")
def test_jitter_never_exceeds_max_wait(sleep):
    policy = RetryPolicy(max_retries=2, initial_delay=10, factor=3, max_wait=12, jitter=1.0)
    obj = Flaky(_status_error(502), _status_error(502), policy=policy)
    obj.get()
    assert all(c.args[0] <= 12 for c in sleep.call_args_list)


@patch("time.sleep")
def test_default_cap_limits_a_huge_retry_after(sleep):
    policy = RetryPolicy(max_retries=1)
    obj = Flaky(_status_error(429, {"Retry-After": "3600"}), policy=policy)
    obj.get()
    assert sleep.call_args[0][0] == 300


def test_from_env_jitter(monkeypatch):
    monkeypatch.setenv("FOLIOCLIENT_SERVER_ERROR_RETRY_JITTER", "0")
    assert RetryPolicy.from_env().jitter == 0


def test_default_status_codes():
    assert RetryPolicy().status_codes == frozenset({429, 502, 503, 504})


@patch("time.sleep")
def test_status_codes_narrow_what_is_retried(sleep):
    policy = RetryPolicy(max_retries=3, jitter=0, status_codes={503})
    obj = Flaky(_status_error(502), policy=policy)
    with pytest.raises(httpx2.HTTPStatusError):
        obj.get()
    assert obj.calls == 1  # 502 is no longer retried

    obj = Flaky(_status_error(503), policy=policy)
    assert obj.get() == "ok"
    assert obj.calls == 2


@patch("time.sleep")
def test_status_codes_can_be_widened(sleep):
    policy = RetryPolicy(max_retries=1, jitter=0, status_codes={500, 502})
    obj = Flaky(_status_error(500), policy=policy)
    assert obj.get() == "ok"
    assert obj.calls == 2


@patch("time.sleep")
def test_empty_status_codes_still_retry_connection_errors(sleep):
    policy = RetryPolicy(max_retries=2, jitter=0, status_codes=())
    obj = Flaky(_status_error(503), policy=policy)
    with pytest.raises(httpx2.HTTPStatusError):
        obj.get()
    assert obj.calls == 1

    obj = Flaky(httpx2.ConnectError("refused"), policy=policy)
    assert obj.get() == "ok"
    assert obj.calls == 2


@pytest.mark.asyncio
async def test_async_honors_status_codes():
    policy = RetryPolicy(max_retries=2, initial_delay=0.001, jitter=0, status_codes={503})
    obj = Flaky(_status_error(502), policy=policy)
    with pytest.raises(httpx2.HTTPStatusError):
        await obj.aget()
    assert obj.calls == 1


def test_status_codes_accepts_any_iterable_and_is_hashable():
    policy = RetryPolicy(status_codes=[503, 504])
    assert policy.status_codes == frozenset({503, 504})
    hash(policy)


@pytest.mark.parametrize("code", [401, 403])
def test_status_codes_reject_auth_codes(code):
    with pytest.raises(ValueError, match="FolioAuth"):
        RetryPolicy(status_codes={502, code})


@pytest.mark.parametrize("code", [0, 99, 600, "502"])
def test_status_codes_reject_invalid_values(code):
    with pytest.raises(ValueError, match="100-599"):
        RetryPolicy(status_codes={code})


def test_from_env_status_codes(monkeypatch):
    monkeypatch.setenv("FOLIOCLIENT_RETRY_STATUS_CODES", "502, 503")
    assert RetryPolicy.from_env().status_codes == frozenset({502, 503})


def test_from_env_empty_status_codes_means_none(monkeypatch):
    monkeypatch.setenv("FOLIOCLIENT_RETRY_STATUS_CODES", "")
    assert RetryPolicy.from_env().status_codes == frozenset()


def test_from_env_rejects_auth_status_codes(monkeypatch):
    monkeypatch.setenv("FOLIOCLIENT_RETRY_STATUS_CODES", "502,403")
    with pytest.raises(ValueError, match="FolioAuth"):
        RetryPolicy.from_env()


# --- server-directed retries (Retry-After) -------------------------------------------


@patch("time.sleep")
def test_retry_after_is_retried_even_with_retries_off(sleep):
    obj = Flaky(_status_error(503, {"Retry-After": "7"}), policy=RetryPolicy(jitter=0))
    assert obj.get() == "ok"
    assert obj.calls == 2
    assert sleep.call_args[0][0] == 7


@patch("time.sleep")
def test_retry_after_retries_limit_applies(sleep):
    errors = [_status_error(503, {"Retry-After": "1"}) for _ in range(5)]
    obj = Flaky(*errors, policy=RetryPolicy(jitter=0, retry_after_retries=2, initial_delay=1))
    with pytest.raises(httpx2.HTTPStatusError):
        obj.get()
    assert obj.calls == 3  # first attempt + 2 retries


@patch("time.sleep")
def test_retry_after_retries_zero_turns_it_off(sleep):
    obj = Flaky(
        _status_error(503, {"Retry-After": "1"}), policy=RetryPolicy(retry_after_retries=0)
    )
    with pytest.raises(httpx2.HTTPStatusError):
        obj.get()
    assert obj.calls == 1
    sleep.assert_not_called()


@patch("time.sleep")
def test_503_without_retry_after_is_not_retried_with_retries_off(sleep):
    obj = Flaky(_status_error(503), policy=RetryPolicy(jitter=0))
    with pytest.raises(httpx2.HTTPStatusError):
        obj.get()
    assert obj.calls == 1
    sleep.assert_not_called()


@patch("time.sleep")
def test_connection_errors_are_not_retried_with_retries_off(sleep):
    obj = Flaky(httpx2.ConnectError("x"), policy=RetryPolicy(jitter=0))
    with pytest.raises(httpx2.ConnectError):
        obj.get()
    assert obj.calls == 1


@patch("time.sleep")
def test_larger_max_retries_wins_for_retry_after(sleep):
    errors = [_status_error(503, {"Retry-After": "1"}) for _ in range(4)]
    policy = RetryPolicy(jitter=0, max_retries=4, retry_after_retries=1, initial_delay=1)
    obj = Flaky(*errors, policy=policy)
    assert obj.get() == "ok"
    assert obj.calls == 5


@patch("time.sleep")
def test_retry_after_on_a_status_outside_status_codes_is_not_retried(sleep):
    policy = RetryPolicy(jitter=0, status_codes=frozenset({429}))
    obj = Flaky(_status_error(503, {"Retry-After": "1"}), policy=policy)
    with pytest.raises(httpx2.HTTPStatusError):
        obj.get()
    assert obj.calls == 1


@patch("time.sleep")
def test_retry_after_on_a_non_retryable_status_is_ignored(sleep):
    obj = Flaky(_status_error(500, {"Retry-After": "1"}), policy=RetryPolicy(jitter=0))
    with pytest.raises(httpx2.HTTPStatusError):
        obj.get()
    assert obj.calls == 1


@patch("time.sleep")
def test_retry_after_cap_applies_when_retries_off(sleep):
    obj = Flaky(
        _status_error(503, {"Retry-After": "3600"}), policy=RetryPolicy(jitter=0, max_wait=30)
    )
    obj.get()
    assert sleep.call_args[0][0] == 30


@pytest.mark.asyncio
@patch("asyncio.sleep")
async def test_async_retry_after_is_retried_even_with_retries_off(sleep):
    obj = Flaky(_status_error(503, {"Retry-After": "9"}), policy=RetryPolicy(jitter=0))
    assert await obj.aget() == "ok"
    assert obj.calls == 2
    assert sleep.call_args[0][0] == 9


def test_retry_after_retries_default_and_validation():
    assert RetryPolicy().retry_after_retries == 5
    with pytest.raises(ValueError, match="retry_after_retries"):
        RetryPolicy(retry_after_retries=-1)


def test_from_env_retry_after_retries(monkeypatch):
    assert RetryPolicy.from_env().retry_after_retries == 5
    monkeypatch.setenv("FOLIOCLIENT_RETRY_AFTER_RETRIES", "0")
    assert RetryPolicy.from_env().retry_after_retries == 0
    monkeypatch.setenv("FOLIOCLIENT_RETRY_AFTER_RETRIES", "9")
    assert RetryPolicy.from_env().retry_after_retries == 9


# --- writes and sidecar "not forwarded" 503s -------------------------------------------


def _sidecar_503(code, headers=None):
    request = httpx2.Request("POST", "https://a")
    response = httpx2.Response(
        503,
        request=request,
        headers=headers or {"Retry-After": "5"},
        json={"errors": [{"message": "Retry later", "code": code}]},
    )
    return httpx2.HTTPStatusError("503", request=request, response=response)


class Writer:
    def __init__(self, *errors, policy=None):
        self.errors = list(errors)
        self.calls = 0
        if policy is not None:
            self._retry_policy = policy

    @retry_if_idempotent
    def post(self, *, idempotent=False):
        self.calls += 1
        if self.errors:
            raise self.errors.pop(0)
        return "ok"

    @retry_if_idempotent
    async def apost(self, *, idempotent=False):
        self.calls += 1
        if self.errors:
            raise self.errors.pop(0)
        return "ok"


_NOT_FORWARDED = [
    "entitlements_not_loaded_error",
    "routes_not_initialized_error",
    "mod_users_keycloak_target_not_resolved_error",
]


@pytest.mark.parametrize("code", _NOT_FORWARDED)
@patch("time.sleep")
def test_unflagged_write_retries_a_503_the_sidecar_never_forwarded(sleep, code):
    obj = Writer(_sidecar_503(code), policy=RetryPolicy(jitter=0))
    assert obj.post() == "ok"
    assert obj.calls == 2
    assert sleep.call_args[0][0] == 5


@pytest.mark.parametrize("code", _NOT_FORWARDED)
@patch("time.sleep")
def test_not_forwarded_503_is_retried_without_a_retry_after_header(sleep, code):
    obj = Writer(_sidecar_503(code, {"X-Other": "1"}), policy=RetryPolicy(jitter=0))
    assert obj.post() == "ok"
    assert obj.calls == 2


@patch("time.sleep")
def test_unflagged_write_does_not_retry_the_sidecar_egress_503(sleep):
    # authorization_error is the egress-401 case: the module had already started the request.
    obj = Writer(_sidecar_503("authorization_error"), policy=RetryPolicy(jitter=0))
    with pytest.raises(httpx2.HTTPStatusError):
        obj.post()
    assert obj.calls == 1


@patch("time.sleep")
def test_unflagged_write_does_not_retry_a_plain_503_with_retry_after(sleep):
    obj = Writer(_status_error(503, {"Retry-After": "5"}), policy=RetryPolicy(jitter=0))
    with pytest.raises(httpx2.HTTPStatusError):
        obj.post()
    assert obj.calls == 1


@patch("time.sleep")
def test_unflagged_write_does_not_retry_connection_errors(sleep):
    obj = Writer(httpx2.ConnectError("x"), policy=RetryPolicy(jitter=0, max_retries=3))
    with pytest.raises(httpx2.ConnectError):
        obj.post()
    assert obj.calls == 1


@patch("time.sleep")
def test_unflagged_write_limit_is_retry_after_retries_not_max_retries(sleep):
    errors = [_sidecar_503("routes_not_initialized_error") for _ in range(6)]
    obj = Writer(*errors, policy=RetryPolicy(jitter=0, max_retries=9, retry_after_retries=2))
    with pytest.raises(httpx2.HTTPStatusError):
        obj.post()
    assert obj.calls == 3


@patch("time.sleep")
def test_unflagged_write_not_forwarded_retry_can_be_turned_off(sleep):
    obj = Writer(
        _sidecar_503("routes_not_initialized_error"), policy=RetryPolicy(retry_after_retries=0)
    )
    with pytest.raises(httpx2.HTTPStatusError):
        obj.post()
    assert obj.calls == 1


@patch("time.sleep")
def test_not_forwarded_503_respects_status_codes(sleep):
    policy = RetryPolicy(jitter=0, status_codes=frozenset({502}))
    obj = Writer(_sidecar_503("routes_not_initialized_error"), policy=policy)
    with pytest.raises(httpx2.HTTPStatusError):
        obj.post()
    assert obj.calls == 1


@pytest.mark.parametrize("body", [b"", b"not json", b"[]", b'{"errors": []}', b'{"errors": [1]}'])
@patch("time.sleep")
def test_unreadable_503_body_is_not_treated_as_not_forwarded(sleep, body):
    request = httpx2.Request("POST", "https://a")
    response = httpx2.Response(503, request=request, content=body)
    err = httpx2.HTTPStatusError("503", request=request, response=response)
    obj = Writer(err, policy=RetryPolicy(jitter=0))
    with pytest.raises(httpx2.HTTPStatusError):
        obj.post()
    assert obj.calls == 1


@patch("time.sleep")
def test_flagged_write_still_uses_max_retries_for_other_failures(sleep):
    obj = Writer(httpx2.ConnectError("x"), policy=RetryPolicy(jitter=0, max_retries=1))
    assert obj.post(idempotent=True) == "ok"
    assert obj.calls == 2


@pytest.mark.asyncio
@patch("asyncio.sleep")
async def test_async_unflagged_write_retries_a_not_forwarded_503(sleep):
    obj = Writer(_sidecar_503("entitlements_not_loaded_error"), policy=RetryPolicy(jitter=0))
    assert await obj.apost() == "ok"
    assert obj.calls == 2


@patch("time.sleep")
def test_429_with_retry_after_is_retried_with_retries_off(sleep):
    obj = Flaky(_status_error(429, {"Retry-After": "7"}), policy=RetryPolicy(jitter=0))
    assert obj.get() == "ok"
    assert obj.calls == 2
    assert sleep.call_args[0][0] == 7


@patch("time.sleep")
def test_429_without_retry_after_is_not_retried_with_retries_off(sleep):
    obj = Flaky(_status_error(429), policy=RetryPolicy(jitter=0))
    with pytest.raises(httpx2.HTTPStatusError):
        obj.get()
    assert obj.calls == 1


@patch("time.sleep")
def test_unflagged_write_does_not_retry_a_429_with_retry_after(sleep):
    obj = Writer(_status_error(429, {"Retry-After": "7"}), policy=RetryPolicy(jitter=0))
    with pytest.raises(httpx2.HTTPStatusError):
        obj.post()
    assert obj.calls == 1


# --- Retry-After parsing ------------------------------------------------------------


@pytest.mark.parametrize("value", ["inf", "-inf", "nan", "1e400", "Infinity"])
def test_retry_after_ignores_non_finite_values(value):
    assert _retry_after(_status_error(503, {"Retry-After": value})) is None


@pytest.mark.parametrize(
    ("value", "expected"),
    [("7", 7.0), ("0", 0.0), ("-5", 0.0), ("2.5", 2.5), ("garbage", None), ("", None)],
)
def test_retry_after_seconds(value, expected):
    assert _retry_after(_status_error(503, {"Retry-After": value})) == expected


def test_retry_after_http_date_in_gmt_and_in_the_past():
    from datetime import datetime, timedelta, timezone
    from email.utils import format_datetime

    now = datetime.now(timezone.utc)
    future = format_datetime(now + timedelta(seconds=120), usegmt=True)
    past = format_datetime(now - timedelta(seconds=120), usegmt=True)
    assert 100 < _retry_after(_status_error(503, {"Retry-After": future})) <= 121
    assert _retry_after(_status_error(503, {"Retry-After": past})) == 0.0


def test_retry_after_date_with_no_offset_is_utc_not_local_time(monkeypatch):
    """A date ending in "-0000" parses as naive; it must not be read in the local zone."""
    import time as time_module
    from datetime import datetime, timedelta, timezone
    from email.utils import format_datetime

    naive_utc = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(seconds=120)
    value = format_datetime(naive_utc)
    assert value.endswith("-0000")

    monkeypatch.setenv("TZ", "America/Chicago")
    time_module.tzset()
    try:
        assert 100 < _retry_after(_status_error(503, {"Retry-After": value})) <= 121
    finally:
        monkeypatch.undo()
        time_module.tzset()


@patch("time.sleep")
def test_non_finite_retry_after_does_not_stall_an_unlimited_policy(sleep):
    policy = RetryPolicy(jitter=0, max_retries=1, initial_delay=2, max_wait=float("inf"))
    obj = Flaky(_status_error(503, {"Retry-After": "inf"}), policy=policy)
    assert obj.get() == "ok"
    assert sleep.call_args[0][0] == 2


# --- RetryPolicy validation ---------------------------------------------------------


@pytest.mark.parametrize(
    ("kwargs", "exc"),
    [
        ({"max_retries": -1}, ValueError),
        ({"max_retries": "1"}, TypeError),
        ({"max_retries": 1.5}, TypeError),
        ({"max_retries": True}, TypeError),
        ({"retry_after_retries": -1}, ValueError),
        ({"initial_delay": -1}, ValueError),
        ({"initial_delay": float("inf")}, ValueError),
        ({"initial_delay": "5"}, TypeError),
        ({"max_wait": -1}, ValueError),
        ({"max_wait": float("nan")}, ValueError),
        ({"jitter": -2}, ValueError),
        ({"jitter": float("inf")}, ValueError),
        ({"factor": 0.5}, ValueError),
        ({"factor": None}, TypeError),
    ],
)
def test_invalid_policy_values_are_rejected_at_construction(kwargs, exc):
    name = next(iter(kwargs))
    with pytest.raises(exc, match=name):
        RetryPolicy(**kwargs)


def test_valid_edge_values_are_accepted():
    RetryPolicy(max_retries=0, initial_delay=0, factor=1, jitter=0, max_wait=float("inf"))
    RetryPolicy(initial_delay=2, max_wait=60, jitter=1)  # ints are fine for float fields


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("FOLIOCLIENT_MAX_SERVER_ERROR_RETRIES", "abc"),
        ("FOLIOCLIENT_SERVER_ERROR_RETRY_DELAY", "five"),
        ("FOLIOCLIENT_SERVER_ERROR_RETRY_FACTOR", "x"),
        ("FOLIOCLIENT_SERVER_ERROR_MAX_WAIT", "soon"),
        ("FOLIOCLIENT_SERVER_ERROR_RETRY_JITTER", "?"),
        ("FOLIOCLIENT_RETRY_AFTER_RETRIES", "1.5"),
        ("FOLIOCLIENT_RETRY_STATUS_CODES", "502;503"),
    ],
)
def test_unparsable_env_values_name_the_variable(monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(ValueError, match=name):
        RetryPolicy.from_env()


def test_out_of_range_env_values_are_rejected(monkeypatch):
    monkeypatch.setenv("FOLIOCLIENT_SERVER_ERROR_RETRY_JITTER", "-1")
    with pytest.raises(ValueError, match="jitter"):
        RetryPolicy.from_env()


# --- deprecation warning placement and advice ----------------------------------------


def test_removed_env_var_warning_points_at_the_caller(monkeypatch):
    import warnings

    monkeypatch.setenv("SERVER_ERROR_RETRY_DELAY", "3")
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        RetryPolicy.from_env()
    assert [w.filename for w in caught] == [__file__]


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("SERVER_ERROR_RETRIES_MAX", "FOLIOCLIENT_MAX_SERVER_ERROR_RETRIES"),
        ("SERVER_ERROR_RETRY_DELAY", "FOLIOCLIENT_SERVER_ERROR_RETRY_DELAY"),
        ("SERVER_ERROR_RETRY_FACTOR", "FOLIOCLIENT_SERVER_ERROR_RETRY_FACTOR"),
        ("AUTH_ERROR_RETRIES_MAX", "handled by FolioAuth"),
        ("AUTH_ERROR_RETRY_DELAY", "handled by FolioAuth"),
        ("AUTH_ERROR_RETRY_FACTOR", "handled by FolioAuth"),
        ("FOLIOCLIENT_AUTH_ERROR_MAX_WAIT", "handled by FolioAuth"),
    ],
)
def test_removed_env_var_advice(monkeypatch, name, expected):
    monkeypatch.setenv(name, "3")
    with pytest.warns(DeprecationWarning, match=name) as caught:
        RetryPolicy.from_env()
    assert expected in str(caught[0].message)
