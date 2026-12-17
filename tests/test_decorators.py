"""Tests for the decorators module."""

import inspect
import time
import types
import httpx2
import pytest
from unittest.mock import Mock, AsyncMock, patch
import httpx2

from folioclient.decorators import (
    handle_remote_protocol_error,
    use_client_session,
    use_client_session_with_generator,
)
from folioclient.exceptions import FolioConnectionError


def _create_mock_response(status_code: int) -> Mock:
    """Helper to create a mock httpx2.Response with a status code."""
    mock_response = Mock(spec=httpx2.Response)
    mock_response.status_code = status_code
    return mock_response


acceptable_errors_side_effect = [
    httpx2.HTTPStatusError("error 502", request=None, response=_create_mock_response(502)),
    httpx2.HTTPStatusError("error 503", request=None, response=_create_mock_response(503)),
    httpx2.HTTPStatusError("error 504", request=None, response=_create_mock_response(504)),
    "test",
]

all_errors_side_effect = acceptable_errors_side_effect.copy()
all_errors_side_effect.insert(
    3, httpx2.HTTPStatusError("error 500", request=None, response=_create_mock_response(500))
)

acceptable_auth_errors_side_effect = [
    httpx2.HTTPStatusError("error 403", request=None, response=_create_mock_response(403)),
    "test",
]


class MockFolioClient:
    """Mock FolioClient for testing the decorator"""
    
    def __init__(self):
        self.httpx_client = Mock()
        self.async_httpx_client = AsyncMock()
        self.http_timeout = 30
        self.ssl_verify = True
        self.gateway_url = "https://test.folio.org"
        self.folio_auth = Mock()
        self.is_closed = False
        
        # Mock client properties
        self.httpx_client.is_closed = False
        self.async_httpx_client.is_closed = False
    
    def get_folio_http_client(self):
        """Mock implementation of get_folio_http_client"""
        mock_client = Mock()
        mock_client.is_closed = False
        return mock_client
    
    def get_folio_http_client_async(self):
        """Mock implementation of get_folio_http_client_async"""
        mock_async_client = AsyncMock()
        mock_async_client.is_closed = False
        return mock_async_client


class TestHandleRemoteProtocolErrorDecorator:
    """Test cases for the handle_remote_protocol_error decorator"""

    def test_sync_method_success_no_error(self):
        """Test that sync methods work normally when no error occurs"""
        client = MockFolioClient()
        
        @handle_remote_protocol_error
        def test_method(self):
            return "success"
        
        result = test_method(client)
        assert result == "success"



    
    @pytest.mark.asyncio
    async def test_async_method_success_no_error(self):
        """Test that async methods work normally when no error occurs"""
        client = MockFolioClient()
        
        @handle_remote_protocol_error
        async def test_method(self):
            return "async success"
        
        result = await test_method(client)
        assert result == "async success"

    


    def test_other_exceptions_not_caught_sync(self):
        """Test that other exceptions are not caught by sync decorator"""
        client = MockFolioClient()
        
        @handle_remote_protocol_error
        def test_method(self):
            raise ValueError("Different error")
        
        with pytest.raises(ValueError, match="Different error"):
            test_method(client)

    @pytest.mark.asyncio
    async def test_other_exceptions_not_caught_async(self):
        """Test that other exceptions are not caught by async decorator"""
        client = MockFolioClient()
        
        @handle_remote_protocol_error
        async def test_method(self):
            raise ValueError("Different async error")
        
        with pytest.raises(ValueError, match="Different async error"):
            await test_method(client)

    def test_decorator_preserves_function_metadata_sync(self):
        """Test that decorator preserves function metadata for sync functions"""
        @handle_remote_protocol_error
        def test_function():
            """Test docstring"""
            pass
        
        assert test_function.__name__ == "test_function"
        assert test_function.__doc__ == "Test docstring"

    def test_decorator_preserves_function_metadata_async(self):
        """Test that decorator preserves function metadata for async functions"""
        @handle_remote_protocol_error
        async def async_test_function():
            """Async test docstring"""
            pass
        
        assert async_test_function.__name__ == "async_test_function"
        assert async_test_function.__doc__ == "Async test docstring"

    def test_decorator_detects_async_function_correctly(self):
        """Test that decorator correctly detects async vs sync functions"""
        
        @handle_remote_protocol_error
        def sync_func():
            return "sync"
        
        @handle_remote_protocol_error
        async def async_func():
            return "async"
        
        # Sync function should not be a coroutine function
        assert not inspect.iscoroutinefunction(sync_func)
        
        # Async function should be a coroutine function
        assert inspect.iscoroutinefunction(async_func)

    def test_method_arguments_passed_through_sync(self):
        """Test that method arguments are correctly passed through for sync methods"""
        client = MockFolioClient()
        
        @handle_remote_protocol_error
        def test_method(self, arg1, arg2, kwarg1=None):
            return f"{arg1}-{arg2}-{kwarg1}"
        
        result = test_method(client, "a", "b", kwarg1="c")
        assert result == "a-b-c"

    @pytest.mark.asyncio
    async def test_method_arguments_passed_through_async(self):
        """Test that method arguments are correctly passed through for async methods"""
        client = MockFolioClient()
        
        @handle_remote_protocol_error
        async def test_method(self, arg1, arg2, kwarg1=None):
            return f"{arg1}-{arg2}-{kwarg1}"
        
        result = await test_method(client, "x", "y", kwarg1="z")
        assert result == "x-y-z"




def test_use_client_session_sync_and_async():
    # Use existing MockFolioClient from this file
    client = MockFolioClient()

    # Make get_folio_http_client return a context manager
    class CM:
        def __enter__(self):
            m = Mock()
            m.is_closed = False
            return m

        def __exit__(self, exc_type, exc, tb):
            return False

    client.get_folio_http_client = Mock(return_value=CM())

    @use_client_session
    def test_method(self, x):
        return x * 2

    # No existing client -> uses temp client and returns
    result = test_method(client, 3)
    assert result == 6

    # Now set an existing client that's open
    client.httpx_client = Mock()
    client.httpx_client.is_closed = False

    result = test_method(client, 4)
    assert result == 8

    # When closed -> raises FolioClientClosed
    client.is_closed = True
    with pytest.raises(Exception):
        test_method(client, 1)


@pytest.mark.asyncio
async def test_use_client_session_async_and_generator():
    client = MockFolioClient()

    class AsyncCM:
        async def __aenter__(self):
            m = AsyncMock()
            m.is_closed = False
            return m

        async def __aexit__(self, exc_type, exc, tb):
            return False

    client.get_folio_http_client_async = Mock(return_value=AsyncCM())

    @use_client_session
    async def test_method(self, x):
        return x + 1

    result = await test_method(client, 5)
    assert result == 6

    # Generator variant (sync)
    client = MockFolioClient()
    class CM2:
        def __enter__(self):
            m = Mock()
            m.is_closed = False
            return m

        def __exit__(self, exc_type, exc, tb):
            return False

    client.get_folio_http_client = Mock(return_value=CM2())

    @use_client_session_with_generator
    def gen_method(self):
        for i in range(3):
            yield i

    assert list(gen_method(client)) == [0, 1, 2]

    # Async generator variant
    client = MockFolioClient()
    client.get_folio_http_client_async = Mock(return_value=AsyncCM())

    @use_client_session_with_generator
    async def agen_method(self):
        for i in range(2):
            yield i

    results = []
    async for v in agen_method(client):
        results.append(v)

    assert results == [0, 1]


def test_use_client_session_with_generator_creates_temp_client():
    class FakeCM:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

    class C:
        def __init__(self):
            self.is_closed = False

        def get_folio_http_client(self):
            return FakeCM()

        @use_client_session
        def gen(self):
            yield 1
            yield 2

    c = C()
    out = list(c.gen())
    assert out == [1, 2]


@pytest.mark.asyncio
async def test_use_client_session_with_generator_async_creates_temp_client():
    class FakeAsyncCM:
        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

    class C:
        def __init__(self):
            self.is_closed = False

        def get_folio_http_client_async(self):
            return FakeAsyncCM()

        @use_client_session_with_generator
        async def gen(self):
            yield 10
            yield 20

    c = C()
    items = []
    async for v in c.gen():
        items.append(v)
    assert items == [10, 20]






def test_use_client_session_with_generator_reuse_client_sync():
    class C:
        def __init__(self):
            self.httpx_client = types.SimpleNamespace(is_closed=False)
            self.is_closed = False

        def get_folio_http_client(self):
            raise AssertionError("should not be called")

        @use_client_session_with_generator
        def gen(self):
            yield "a"
            yield "b"

    c = C()
    out = list(c.gen())
    assert out == ["a", "b"]


def test_use_client_session_with_generator_closed_raises_sync():
    from folioclient.exceptions import FolioClientClosed

    class C:
        def __init__(self):
            self.httpx_client = types.SimpleNamespace(is_closed=False)
            self.is_closed = True

        def get_folio_http_client(self):
            raise AssertionError("should not be called")

        @use_client_session_with_generator
        def gen(self):
            yield 1

    c = C()
    with pytest.raises(FolioClientClosed):
        list(c.gen())


@pytest.mark.asyncio
async def test_use_client_session_with_generator_reuse_client_async():
    class FakeAsyncClient:
        def __init__(self):
            self.is_closed = False

    class C:
        def __init__(self):
            self.async_httpx_client = FakeAsyncClient()
            self.is_closed = False

        def get_folio_http_client_async(self):
            raise AssertionError("should not be called")

        @use_client_session_with_generator
        async def gen(self):
            yield 7
            yield 8

    c = C()
    items = []
    async for v in c.gen():
        items.append(v)
    assert items == [7, 8]


@pytest.mark.asyncio
async def test_use_client_session_with_generator_closed_raises_async():
    from folioclient.exceptions import FolioClientClosed

    class FakeAsyncClient:
        def __init__(self):
            self.is_closed = False

    class C:
        def __init__(self):
            self.async_httpx_client = FakeAsyncClient()
            self.is_closed = True

        def get_folio_http_client_async(self):
            raise AssertionError("should not be called")

        @use_client_session_with_generator
        async def gen(self):
            yield 1

    c = C()
    with pytest.raises(FolioClientClosed):
        async for _ in c.gen():
            pass








def test_use_client_session_raises_when_closed():
    class C:
        def __init__(self):
            # Provide an existing httpx_client that is not closed so the decorator
            # does not create a temp client. Mark the client as open but the
            # FolioClient itself as closed to trigger the FolioClientClosed path.
            self.httpx_client = __import__('types').SimpleNamespace(is_closed=False)
            self.is_closed = True

        def get_folio_http_client(self):
            class CM:
                def __enter__(self):
                    return self

                def __exit__(self, exc_type, exc, tb):
                    return False

            return CM()

        @use_client_session
        def call(self):
            return "ok"

    c = C()
    with pytest.raises(Exception):
        c.call()


@pytest.mark.asyncio
async def test_use_client_session_reuse_client_async():
    # When an async client already exists and the FolioClient is open,
    # the decorator should simply call the wrapped coroutine and return its value.
    class FakeAsyncClient:
        def __init__(self):
            self.is_closed = False

    class C:
        def __init__(self):
            self.async_httpx_client = FakeAsyncClient()
            self.is_closed = False

        def get_folio_http_client_async(self):
            raise AssertionError("should not be called")

        @use_client_session
        async def call(self):
            return "async-ok"

    c = C()
    res = await c.call()
    assert res == "async-ok"


@pytest.mark.asyncio
async def test_use_client_session_closed_raises_async():
    from folioclient.exceptions import FolioClientClosed

    class FakeAsyncClient:
        def __init__(self):
            self.is_closed = False

    class C:
        def __init__(self):
            self.async_httpx_client = FakeAsyncClient()
            # Mark the FolioClient as closed to force the closed branch
            self.is_closed = True

        def get_folio_http_client_async(self):
            raise AssertionError("should not be called")

        @use_client_session
        async def call(self):
            return "async-ok"

    c = C()
    with pytest.raises(FolioClientClosed):
        await c.call()


def test_use_client_session_with_generator_closed_raises_sync_explicit():
    # Explicitly advance the generator to ensure the wrapper body executes
    from folioclient.exceptions import FolioClientClosed

    class C:
        def __init__(self):
            self.httpx_client = __import__('types').SimpleNamespace(is_closed=False)
            self.is_closed = True

        @use_client_session_with_generator
        def gen(self):
            yield 1

    c = C()
    g = c.gen()
    with pytest.raises(FolioClientClosed):
        next(g)


@pytest.mark.asyncio
async def test_use_client_session_with_generator_closed_raises_async_explicit():
    # Explicitly advance the async generator to ensure the async wrapper body executes
    from folioclient.exceptions import FolioClientClosed

    class C:
        def __init__(self):
            class FakeAsyncClient:
                def __init__(self):
                    self.is_closed = False

            self.async_httpx_client = FakeAsyncClient()
            self.is_closed = True

        @use_client_session_with_generator
        async def gen(self):
            yield 1

    c = C()
    agen = c.gen()
    with pytest.raises(FolioClientClosed):
        await agen.asend(None)


@pytest.mark.asyncio
async def test_use_client_session_with_generator_reuse_client_async_advance():
    # Advance the async generator manually to ensure the async-for and yield
    # statements in the decorator are executed (covers lines 320-321).
    class FakeAsyncClient:
        def __init__(self):
            self.is_closed = False

    class C:
        def __init__(self):
            self.async_httpx_client = FakeAsyncClient()
            self.is_closed = False

        @use_client_session_with_generator
        async def gen(self):
            yield "x"
            yield "y"

    c = C()
    agen = c.gen()
    first = await agen.asend(None)
    assert first == "x"
    second = await agen.asend(None)
    assert second == "y"
    # generator should now be exhausted
    with pytest.raises(StopAsyncIteration):
        await agen.asend(None)


class TestRemoteProtocolErrorRecovery:
    """A dropped pooled connection is retried once on the same client, then on a rebuilt one."""

    @staticmethod
    def _client():
        client = MockFolioClient()
        client.get_folio_http_client = Mock(side_effect=lambda: Mock(is_closed=False))
        client.get_folio_http_client_async = Mock(side_effect=lambda: AsyncMock(is_closed=False))
        return client

    @staticmethod
    def _flaky(failures, *, is_async=False, **sig):
        calls = {"n": 0}

        def body(self, **kwargs):
            calls["n"] += 1
            if calls["n"] <= failures:
                raise httpx2.RemoteProtocolError("Server disconnected")
            return "ok"

        if is_async:

            async def method(self, **kwargs):
                return body(self, **kwargs)

        else:

            def method(self, **kwargs):
                return body(self, **kwargs)

        return method, calls

    def test_first_failure_retries_on_the_same_client_without_closing_it(self):
        client = self._client()
        original = client.httpx_client
        method, calls = self._flaky(1)

        assert handle_remote_protocol_error(method)(client) == "ok"

        assert calls["n"] == 2
        assert client.httpx_client is original
        original.close.assert_not_called()
        client.get_folio_http_client.assert_not_called()

    def test_second_failure_rebuilds_the_client_without_closing_the_old_one(self):
        client = self._client()
        original = client.httpx_client
        method, calls = self._flaky(2)

        assert handle_remote_protocol_error(method)(client) == "ok"

        assert calls["n"] == 3
        assert client.httpx_client is not original
        client.get_folio_http_client.assert_called_once()
        original.close.assert_not_called()  # others may still be using it
        assert client.__dict__["_retired_http_clients"] == [original]

    def test_a_third_failure_is_raised(self):
        client = self._client()
        method, calls = self._flaky(3)
        wrapped = handle_remote_protocol_error(method)
        with pytest.raises(httpx2.RemoteProtocolError):
            wrapped(client)
        assert calls["n"] == 3

    def test_no_persistent_client_means_no_rebuild(self):
        """The retry already uses a fresh temporary client, so nothing is left behind."""
        for existing in (None, Mock(is_closed=True)):
            client = self._client()
            client.httpx_client = existing
            method, calls = self._flaky(2)

            assert handle_remote_protocol_error(method)(client) == "ok"

            client.get_folio_http_client.assert_not_called()
            assert client.httpx_client is existing
            assert "_retired_http_clients" not in client.__dict__

    def test_rebuild_is_skipped_if_another_call_already_replaced_the_client(self):
        client = self._client()
        replacement = Mock(is_closed=False)
        calls = {"n": 0}

        def method(self):
            calls["n"] += 1
            if calls["n"] == 2:
                self.httpx_client = replacement  # another thread rebuilt it meanwhile
            if calls["n"] <= 2:
                raise httpx2.RemoteProtocolError("dropped")
            return "ok"

        assert handle_remote_protocol_error(method)(client) == "ok"
        assert client.httpx_client is replacement
        client.get_folio_http_client.assert_not_called()

    def test_concurrent_failures_rebuild_only_once(self):
        import threading

        client = self._client()
        barrier = threading.Barrier(8)
        lock = threading.Lock()
        state = {"calls": 0}

        def flaky(self):
            with lock:
                state["calls"] += 1
                n = state["calls"]
            if n <= 8:
                barrier.wait(timeout=5)  # all eight fail on the shared client together
            if n <= 16:
                raise httpx2.RemoteProtocolError("dropped")
            return "ok"

        wrapped = handle_remote_protocol_error(flaky)
        results = []

        def run():
            try:
                results.append(wrapped(client))
            except httpx2.RemoteProtocolError as e:
                results.append(e)

        threads = [threading.Thread(target=run) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10)

        assert len(results) == 8
        assert client.get_folio_http_client.call_count == 1
        assert len(client.__dict__["_retired_http_clients"]) == 1

    def test_writes_are_not_replayed_without_the_idempotent_flag(self):
        client = self._client()
        calls = {"n": 0}

        def post(self, *, idempotent=False):
            calls["n"] += 1
            raise httpx2.RemoteProtocolError("dropped")

        wrapped = handle_remote_protocol_error(post)
        with pytest.raises(httpx2.RemoteProtocolError):
            wrapped(client)
        assert calls["n"] == 1

    def test_writes_are_replayed_with_the_idempotent_flag(self):
        client = self._client()
        calls = {"n": 0}

        def put(self, *, idempotent=False):
            calls["n"] += 1
            if calls["n"] == 1:
                raise httpx2.RemoteProtocolError("dropped")
            return "ok"

        assert handle_remote_protocol_error(put)(client, idempotent=True) == "ok"
        assert calls["n"] == 2

    def test_methods_without_the_keyword_are_always_replayed(self):
        client = self._client()
        method, calls = self._flaky(1)
        assert handle_remote_protocol_error(method)(client) == "ok"
        assert calls["n"] == 2

    @pytest.mark.asyncio
    async def test_async_first_failure_retries_on_the_same_client(self):
        client = self._client()
        original = client.async_httpx_client
        method, calls = self._flaky(1, is_async=True)

        assert await handle_remote_protocol_error(method)(client) == "ok"

        assert calls["n"] == 2
        assert client.async_httpx_client is original
        original.aclose.assert_not_called()
        client.get_folio_http_client_async.assert_not_called()

    @pytest.mark.asyncio
    async def test_async_second_failure_rebuilds_without_closing(self):
        client = self._client()
        original = client.async_httpx_client
        method, calls = self._flaky(2, is_async=True)

        assert await handle_remote_protocol_error(method)(client) == "ok"

        assert client.async_httpx_client is not original
        original.aclose.assert_not_called()
        assert client.__dict__["_retired_http_clients"] == [original]

    @pytest.mark.asyncio
    async def test_async_no_persistent_client_means_no_rebuild(self):
        client = self._client()
        client.async_httpx_client = None
        method, calls = self._flaky(2, is_async=True)

        assert await handle_remote_protocol_error(method)(client) == "ok"
        client.get_folio_http_client_async.assert_not_called()
        assert client.async_httpx_client is None

    @pytest.mark.asyncio
    async def test_async_writes_need_the_idempotent_flag(self):
        client = self._client()
        calls = {"n": 0}

        async def post(self, *, idempotent=False):
            calls["n"] += 1
            raise httpx2.RemoteProtocolError("dropped")

        wrapped = handle_remote_protocol_error(post)
        with pytest.raises(httpx2.RemoteProtocolError):
            await wrapped(client)
        assert calls["n"] == 1

        calls["n"] = 0
        with pytest.raises(httpx2.RemoteProtocolError):
            await wrapped(client, idempotent=True)
        assert calls["n"] == 3  # same client, rebuilt client, then raised

    def test_logging(self):
        client = self._client()
        method, _ = self._flaky(2)
        with patch("folioclient.decorators.logger.warning") as log:
            handle_remote_protocol_error(method)(client)
        messages = [c.args[0] for c in log.call_args_list]
        assert messages == [
            "Caught httpx2.RemoteProtocolError. Retrying on a new connection.",
            "httpx2.RemoteProtocolError again. Recreated httpx2.Client.",
        ]

