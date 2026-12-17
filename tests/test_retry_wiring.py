"""End-to-end retry tests against a real FolioClient with a scripted transport.

httpx2.Client / AsyncClient are patched so that every client folioclient builds (the
main ones and the bare ones FolioAuth uses for login) talks to an in-process handler
instead of the network. This exercises the real wiring: RetryPolicy on the client,
retry_transient on the method, folio_errors exception translation, and FolioAuth.
"""

import os
from unittest.mock import patch

import httpx2
import pytest

from folioclient import FolioClient, RetryPolicy
from folioclient.exceptions import (
    FolioInternalServerError,
    FolioPermissionError,
    FolioProtocolError,
)

GATEWAY = "https://folio.test"
_RealClient = httpx2.Client
_RealAsyncClient = httpx2.AsyncClient


class Script:
    """Scripted gateway: login always works; /thing replays queued outcomes."""

    def __init__(self, *outcomes):
        self.outcomes = list(outcomes)
        self.thing_calls = 0
        self.login_calls = 0

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        if request.url.path.endswith("/authn/login-with-expiry"):
            self.login_calls += 1
            return httpx2.Response(
                201,
                json={
                    "accessTokenExpiration": "2099-01-01T00:00:00Z",
                    "refreshTokenExpiration": "2099-01-01T00:00:00Z",
                },
                headers=[
                    ("set-cookie", "folioAccessToken=a; Path=/"),
                    ("set-cookie", "folioRefreshToken=r; Path=/"),
                ],
            )
        if not request.url.path.endswith("/thing"):
            return httpx2.Response(404, json={})  # e.g. the ECS probe on __enter__
        self.thing_calls += 1
        outcome = self.outcomes.pop(0) if self.outcomes else httpx2.Response(200, json={"ok": 1})
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def _resp(status, **headers):
    return httpx2.Response(status, headers=headers, json={})


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for key in list(os.environ):
        if key.startswith("FOLIOCLIENT_"):
            monkeypatch.delenv(key)


@pytest.fixture
def make_client(monkeypatch):
    def factory(script: Script, policy: RetryPolicy | None = None, **client_kwargs) -> FolioClient:
        class MockClient(_RealClient):
            def __init__(self, **kwargs):
                kwargs["transport"] = httpx2.MockTransport(script)
                super().__init__(**kwargs)

        class MockAsyncClient(_RealAsyncClient):
            def __init__(self, **kwargs):
                kwargs["transport"] = httpx2.MockTransport(script)
                super().__init__(**kwargs)

        monkeypatch.setattr(httpx2, "Client", MockClient)
        monkeypatch.setattr(httpx2, "AsyncClient", MockAsyncClient)
        return FolioClient(GATEWAY, "diku", "user", "pw", retry_policy=policy, **client_kwargs)

    return factory


@patch("time.sleep")
def test_folio_get_retries_gateway_errors_with_backoff(sleep, make_client):
    script = Script(_resp(502), _resp(503))
    client = make_client(script, RetryPolicy(jitter=0, max_retries=3, initial_delay=2, factor=5))

    assert client.folio_get("/thing") == {"ok": 1}
    assert script.thing_calls == 3
    assert [c.args[0] for c in sleep.call_args_list] == [2, 10]


@patch("time.sleep")
def test_folio_get_retries_connect_error(sleep, make_client):
    script = Script(httpx2.ConnectError("refused"))
    client = make_client(script, RetryPolicy(jitter=0, max_retries=1, initial_delay=1))

    assert client.folio_get("/thing") == {"ok": 1}
    assert script.thing_calls == 2


@patch("time.sleep")
def test_folio_get_retries_timeout(sleep, make_client):
    script = Script(httpx2.ReadTimeout("slow"))
    client = make_client(script, RetryPolicy(jitter=0, max_retries=1, initial_delay=1))

    assert client.folio_get("/thing") == {"ok": 1}
    assert script.thing_calls == 2


@patch("time.sleep")
def test_folio_get_honors_retry_after(sleep, make_client):
    script = Script(_resp(429, **{"Retry-After": "7"}))
    client = make_client(script, RetryPolicy(jitter=0, max_retries=1, initial_delay=1))

    client.folio_get("/thing")
    assert sleep.call_args[0][0] == 7


@patch("time.sleep")
def test_folio_get_does_not_retry_500(sleep, make_client):
    script = Script(_resp(500))
    client = make_client(script, RetryPolicy(jitter=0, max_retries=3, initial_delay=1))

    with pytest.raises(FolioInternalServerError):
        client.folio_get("/thing")
    assert script.thing_calls == 1
    sleep.assert_not_called()


@patch("time.sleep")
def test_folio_get_gives_up_after_max_retries(sleep, make_client):
    script = Script(_resp(502), _resp(502), _resp(502))
    client = make_client(script, RetryPolicy(jitter=0, max_retries=1, initial_delay=1))

    with pytest.raises(httpx2.HTTPStatusError) as exc:
        client.folio_get("/thing")
    assert exc.value.response.status_code == 502
    assert script.thing_calls == 2


def test_default_policy_does_not_retry(make_client):
    script = Script(_resp(502))
    client = make_client(script)  # RetryPolicy.from_env() -> no retries

    with pytest.raises(httpx2.HTTPStatusError):
        client.folio_get("/thing")
    assert script.thing_calls == 1


@patch("time.sleep")
def test_folio_get_rides_out_a_503_with_retry_after_by_default(sleep, make_client):
    script = Script(_resp(503, **{"Retry-After": "5"}), _resp(503, **{"Retry-After": "5"}))
    client = make_client(script)  # default policy: max_retries=0

    assert client.folio_get("/thing") == {"ok": 1}
    assert script.thing_calls == 3
    assert [c.args[0] for c in sleep.call_args_list][0] >= 5


@patch("time.sleep")
def test_folio_get_does_not_retry_503_without_retry_after_by_default(sleep, make_client):
    script = Script(_resp(503))
    client = make_client(script)

    with pytest.raises(httpx2.HTTPStatusError):
        client.folio_get("/thing")
    assert script.thing_calls == 1
    sleep.assert_not_called()


def test_removed_env_var_warning_points_at_the_folioclient_call(make_client, monkeypatch):
    import warnings

    monkeypatch.setenv("SERVER_ERROR_RETRIES_MAX", "3")
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        make_client(Script())
    assert [w.filename for w in caught if issubclass(w.category, DeprecationWarning)] == [
        __file__
    ]


@patch("time.sleep")
def test_policy_comes_from_env_when_not_passed(sleep, make_client, monkeypatch):
    monkeypatch.setenv("FOLIOCLIENT_MAX_SERVER_ERROR_RETRIES", "1")
    monkeypatch.setenv("FOLIOCLIENT_SERVER_ERROR_RETRY_JITTER", "0")
    monkeypatch.setenv("FOLIOCLIENT_SERVER_ERROR_RETRY_DELAY", "4")
    script = Script(_resp(503))
    client = make_client(script)

    client.folio_get("/thing")
    assert sleep.call_args[0][0] == 4


@patch("time.sleep")
def test_persistent_403_is_not_multiplied_by_retries(sleep, make_client, monkeypatch):
    """403 is FolioAuth's job (one delayed replay); the retry policy must not repeat it."""
    monkeypatch.setenv("FOLIOCLIENT_FORBIDDEN_RETRY_DELAY", "0")
    script = Script(_resp(403), _resp(403), _resp(403), _resp(403))
    client = make_client(script, RetryPolicy(jitter=0, max_retries=3, initial_delay=1))

    with pytest.raises(httpx2.HTTPStatusError):
        client.folio_get("/thing")
    assert script.thing_calls == 2


@patch("time.sleep")
def test_login_is_retried(sleep, monkeypatch):
    """login() retries gateway errors from /authn/login-with-expiry."""
    calls = {"n": 0}

    def handler(request):
        if request.url.path.endswith("/authn/login-with-expiry"):
            calls["n"] += 1
            if calls["n"] == 1:
                return _resp(503)
            return Script()(request)
        return httpx2.Response(200, json={})

    class MockClient(_RealClient):
        def __init__(self, **kwargs):
            kwargs["transport"] = httpx2.MockTransport(handler)
            super().__init__(**kwargs)

    monkeypatch.setattr(httpx2, "Client", MockClient)
    FolioClient(GATEWAY, "diku", "user", "pw", retry_policy=RetryPolicy(1, 1))
    assert calls["n"] == 2


@pytest.mark.asyncio
async def test_folio_get_async_retries_with_backoff(make_client):
    script = Script(_resp(502), httpx2.ConnectError("refused"))
    policy = RetryPolicy(jitter=0, max_retries=2, initial_delay=0.001, factor=1)
    client = make_client(script, policy)

    assert await client.folio_get_async("/thing") == {"ok": 1}
    assert script.thing_calls == 3


@pytest.mark.asyncio
async def test_folio_get_async_does_not_retry_500(make_client):
    script = Script(_resp(500))
    client = make_client(script, RetryPolicy(jitter=0, max_retries=3, initial_delay=0.001))

    with pytest.raises(FolioInternalServerError):
        await client.folio_get_async("/thing")
    assert script.thing_calls == 1


def test_remote_protocol_error_retries_on_the_same_client_without_policy(make_client):
    """Stale-connection recovery is independent of RetryPolicy (default: no retries)."""
    script = Script(httpx2.RemoteProtocolError("closed"))
    client = make_client(script)
    with client:
        first = client.httpx_client
        assert client.folio_get("/thing") == {"ok": 1}
        assert client.httpx_client is first
        assert script.thing_calls == 2


def test_a_second_remote_protocol_error_rebuilds_the_client(make_client):
    script = Script(httpx2.RemoteProtocolError("closed"), httpx2.RemoteProtocolError("closed"))
    client = make_client(script)
    with client:
        first = client.httpx_client
        assert client.folio_get("/thing") == {"ok": 1}
        assert client.httpx_client is not first
        assert script.thing_calls == 3


@pytest.mark.asyncio
async def test_async_remote_protocol_error_retries_on_the_same_client(make_client):
    script = Script(httpx2.RemoteProtocolError("closed"))
    client = make_client(script)
    async with client:
        first = client.async_httpx_client
        assert await client.folio_get_async("/thing") == {"ok": 1}
        assert client.async_httpx_client is first
        assert script.thing_calls == 2


@pytest.mark.asyncio
async def test_async_second_remote_protocol_error_rebuilds_the_client(make_client):
    script = Script(httpx2.RemoteProtocolError("closed"), httpx2.RemoteProtocolError("closed"))
    client = make_client(script)
    async with client:
        first = client.async_httpx_client
        assert await client.folio_get_async("/thing") == {"ok": 1}
        assert client.async_httpx_client is not first


def _page(*ids):
    return httpx2.Response(200, json={"things": [{"id": i} for i in ids]})


# A failing second page must be retried without refetching or duplicating page one.
# Query given -> offset pagination; no query -> id-offset pagination.
_GET_ALL_QUERIES = [
    pytest.param("cql.allRecords=1", id="offset"),
    pytest.param(None, id="id-offset"),
]


@pytest.mark.parametrize("query", _GET_ALL_QUERIES)
@patch("time.sleep")
def test_folio_get_all_retries_a_failed_page(sleep, make_client, query):
    script = Script(_page("a", "b"), _resp(502), _page("c"))
    client = make_client(script, RetryPolicy(jitter=0, max_retries=2, initial_delay=1))

    items = list(client.folio_get_all("/thing", "things", query, limit=2))

    assert [i["id"] for i in items] == ["a", "b", "c"]
    assert script.thing_calls == 3
    assert [c.args[0] for c in sleep.call_args_list] == [1]


@pytest.mark.parametrize("query", _GET_ALL_QUERIES)
@patch("time.sleep")
def test_folio_get_all_without_policy_fails_on_transient_page(sleep, make_client, query):
    script = Script(_page("a", "b"), _resp(502))
    client = make_client(script)

    with pytest.raises(httpx2.HTTPStatusError):
        list(client.folio_get_all("/thing", "things", query, limit=2))
    sleep.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("query", _GET_ALL_QUERIES)
async def test_folio_get_all_async_retries_a_failed_page(make_client, query):
    script = Script(_page("a", "b"), httpx2.ConnectError("refused"), _page("c"))
    client = make_client(script, RetryPolicy(jitter=0, max_retries=2, initial_delay=0.001))

    items = [i async for i in client.folio_get_all_async("/thing", "things", query, limit=2)]

    assert [i["id"] for i in items] == ["a", "b", "c"]
    assert script.thing_calls == 3


@patch("time.sleep")
def test_status_codes_apply_through_a_real_client(sleep, make_client):
    narrow = RetryPolicy(jitter=0, max_retries=3, initial_delay=1, status_codes={503})
    script = Script(_resp(502))
    client = make_client(script, narrow)
    with pytest.raises(httpx2.HTTPStatusError):
        client.folio_get("/thing")
    assert script.thing_calls == 1

    wide = RetryPolicy(jitter=0, max_retries=3, initial_delay=1, status_codes={500})
    script = Script(_resp(500))
    assert make_client(script, wide).folio_get("/thing") == {"ok": 1}
    assert script.thing_calls == 2


# --- idempotent=True opts a write into the client's RetryPolicy ---

_WRITES = [
    pytest.param(lambda c, **kw: c.folio_post("/thing", {"a": 1}, **kw), id="post"),
    pytest.param(lambda c, **kw: c.folio_put("/thing", {"a": 1}, **kw), id="put"),
    pytest.param(lambda c, **kw: c.folio_delete("/thing", **kw), id="delete"),
]
_ASYNC_WRITES = [
    pytest.param(lambda c, **kw: c.folio_post_async("/thing", {"a": 1}, **kw), id="post"),
    pytest.param(lambda c, **kw: c.folio_put_async("/thing", {"a": 1}, **kw), id="put"),
    pytest.param(lambda c, **kw: c.folio_delete_async("/thing", **kw), id="delete"),
]
_WRITE_POLICY = RetryPolicy(jitter=0, max_retries=2, initial_delay=1)


@pytest.mark.parametrize("write", _WRITES)
def test_writes_are_not_replayed_after_a_dropped_connection(make_client, write):
    script = Script(httpx2.RemoteProtocolError("closed"))
    client = make_client(script)
    with pytest.raises(FolioProtocolError):
        write(client)
    assert script.thing_calls == 1


@pytest.mark.parametrize("write", _WRITES)
def test_idempotent_writes_are_replayed_after_a_dropped_connection(make_client, write):
    script = Script(httpx2.RemoteProtocolError("closed"))
    write(make_client(script), idempotent=True)
    assert script.thing_calls == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("write", _ASYNC_WRITES)
async def test_async_writes_are_not_replayed_after_a_dropped_connection(make_client, write):
    script = Script(httpx2.RemoteProtocolError("closed"))
    client = make_client(script)
    with pytest.raises(FolioProtocolError):
        await write(client)
    assert script.thing_calls == 1


@pytest.mark.parametrize("write", _WRITES)
@patch("time.sleep")
def test_writes_are_not_retried_by_default(sleep, make_client, write):
    script = Script(_resp(503), _resp(503))
    client = make_client(script, _WRITE_POLICY)
    with pytest.raises(httpx2.HTTPStatusError):
        write(client)
    assert script.thing_calls == 1
    sleep.assert_not_called()


@pytest.mark.parametrize("write", _WRITES)
@patch("time.sleep")
def test_idempotent_writes_are_retried(sleep, make_client, write):
    script = Script(_resp(503), httpx2.ConnectError("refused"))
    write(make_client(script, _WRITE_POLICY), idempotent=True)
    assert script.thing_calls == 3
    assert [c.args[0] for c in sleep.call_args_list] == [1, 3]


@pytest.mark.parametrize("write", _WRITES)
@patch("time.sleep")
def test_idempotent_write_gives_up_after_max_retries(sleep, make_client, write):
    script = Script(_resp(503), _resp(503), _resp(503))
    client = make_client(script, _WRITE_POLICY)
    with pytest.raises(httpx2.HTTPStatusError):
        write(client, idempotent=True)
    assert script.thing_calls == 3


@patch("time.sleep")
def test_idempotent_write_with_default_policy_does_not_retry(sleep, make_client):
    script = Script(_resp(503))
    client = make_client(script)
    with pytest.raises(httpx2.HTTPStatusError):
        client.folio_post("/thing", {"a": 1}, idempotent=True)
    assert script.thing_calls == 1


@pytest.mark.parametrize("write", _WRITES)
@patch("time.sleep")
def test_writes_with_retry_after_are_not_retried_without_the_flag(sleep, make_client, write):
    script = Script(_resp(503, **{"Retry-After": "5"}))
    client = make_client(script)
    with pytest.raises(httpx2.HTTPStatusError):
        write(client)
    assert script.thing_calls == 1


def _sidecar_resp(code):
    return httpx2.Response(
        503, headers={"Retry-After": "5"}, json={"errors": [{"message": "x", "code": code}]}
    )


@pytest.mark.parametrize("write", _WRITES)
@patch("time.sleep")
def test_writes_survive_a_sidecar_that_has_not_forwarded_the_request(sleep, make_client, write):
    script = Script(_sidecar_resp("routes_not_initialized_error"))
    write(make_client(script))  # no idempotent flag, default policy
    assert script.thing_calls == 2


@pytest.mark.parametrize("write", _WRITES)
@patch("time.sleep")
def test_writes_do_not_retry_the_sidecar_egress_503(sleep, make_client, write):
    script = Script(_sidecar_resp("authorization_error"))
    client = make_client(script)
    with pytest.raises(httpx2.HTTPStatusError):
        write(client)
    assert script.thing_calls == 1


@pytest.mark.parametrize("write", _WRITES)
@patch("time.sleep")
def test_idempotent_writes_honor_retry_after_with_retries_off(sleep, make_client, write):
    script = Script(_resp(503, **{"Retry-After": "5"}))
    write(make_client(script), idempotent=True)
    assert script.thing_calls == 2


@patch("time.sleep")
def test_idempotent_write_does_not_retry_500(sleep, make_client):
    script = Script(_resp(500))
    client = make_client(script, _WRITE_POLICY)
    with pytest.raises(FolioInternalServerError):
        client.folio_put("/thing", {"a": 1}, idempotent=True)
    assert script.thing_calls == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("write", _ASYNC_WRITES)
async def test_async_writes_default_and_idempotent(make_client, write):
    policy = RetryPolicy(jitter=0, max_retries=2, initial_delay=0.001)

    script = Script(_resp(503))
    client = make_client(script, policy)
    with pytest.raises(httpx2.HTTPStatusError):
        await write(client)
    assert script.thing_calls == 1

    script = Script(_resp(503), httpx2.ConnectError("refused"))
    await write(make_client(script, policy), idempotent=True)
    assert script.thing_calls == 3


@patch("time.sleep")
def test_retried_delete_that_already_took_effect_returns_none(sleep, make_client):
    """A delete whose first attempt was processed but whose reply was lost comes back 404."""
    script = Script(httpx2.ReadTimeout("reply lost"), httpx2.Response(404, text="Not found"))
    client = make_client(script, _WRITE_POLICY)

    assert client.folio_delete("/thing", idempotent=True) is None
    assert script.thing_calls == 2


@pytest.mark.asyncio
async def test_async_delete_of_missing_record_returns_none(make_client):
    script = Script(httpx2.Response(404, text="Not found"))
    assert await make_client(script).folio_delete_async("/thing") is None


@patch("time.sleep")
def test_forbidden_replay_can_be_turned_off_per_client(sleep, make_client):
    """On platforms that pass real errors through, a 403 is a genuine denial: fail at once."""
    script = Script(_resp(403), _resp(403))
    client = make_client(
        script,
        RetryPolicy(jitter=0, max_retries=3, initial_delay=1),
        retry_forbidden=False,
    )

    with pytest.raises(FolioPermissionError):
        client.folio_get("/thing")
    assert script.thing_calls == 1
    sleep.assert_not_called()


@patch("time.sleep")
def test_forbidden_replay_setting_is_per_client(sleep, make_client, monkeypatch):
    """The same process-wide environment gives different results per client setting."""
    monkeypatch.setenv("FOLIOCLIENT_FORBIDDEN_RETRY_DELAY", "0")
    calls = {}
    for name, kwargs in (("replaying", {}), ("strict", {"retry_forbidden": False})):
        script = Script(_resp(403), _resp(403))
        client = make_client(script, **kwargs)
        with pytest.raises(FolioPermissionError):
            client.folio_get("/thing")
        calls[name] = script.thing_calls
    assert calls == {"replaying": 2, "strict": 1}
