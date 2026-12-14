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

    def test_sync_method_handles_remote_protocol_error(self):
        """Test that sync methods handle RemoteProtocolError and retry"""
        client = MockFolioClient()
        call_count = 0
        
        @handle_remote_protocol_error
        def test_method(self):
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                raise httpx2.RemoteProtocolError("Connection failed")
            return "success after retry"
        
        # Mock the get_folio_http_client method to return a new client
        mock_new_client = Mock()
        mock_new_client.is_closed = False
        client.get_folio_http_client = Mock(return_value=mock_new_client)
        
        # Set up existing client
        mock_existing_client = Mock()
        mock_existing_client.is_closed = False
        client.httpx_client = mock_existing_client

        result = test_method(client)
        
        # Should succeed after retry
        assert result == "success after retry"
        assert call_count == 2
        
        # Should have closed old client and created new one
        mock_existing_client.close.assert_called_once()
        client.get_folio_http_client.assert_called_once()

    def test_sync_method_client_already_closed(self):
        """Test sync method when client is already closed"""
        client = MockFolioClient()
        client.httpx_client.is_closed = True
        
        # Mock the get_folio_http_client method
        mock_new_client = Mock()
        mock_new_client.is_closed = False  
        client.get_folio_http_client = Mock(return_value=mock_new_client)

        @handle_remote_protocol_error
        def test_method(self):
            raise httpx2.RemoteProtocolError("Connection failed")

        with pytest.raises(httpx2.RemoteProtocolError):
            test_method(client)
        
        # Should create new client even when existing client is closed
        client.get_folio_http_client.assert_called_once()

    def test_sync_method_no_existing_client(self):
        """Test sync method when no existing client"""
        client = MockFolioClient()
        client.httpx_client = None
        
        # Mock the get_folio_http_client method
        mock_new_client = Mock()
        mock_new_client.is_closed = False
        client.get_folio_http_client = Mock(return_value=mock_new_client)

        @handle_remote_protocol_error
        def test_method(self):
            raise httpx2.RemoteProtocolError("Connection failed")

        with pytest.raises(httpx2.RemoteProtocolError):
            test_method(client)
        
        # Should create new client
        client.get_folio_http_client.assert_called_once()
    
    @pytest.mark.asyncio
    async def test_async_method_success_no_error(self):
        """Test that async methods work normally when no error occurs"""
        client = MockFolioClient()
        
        @handle_remote_protocol_error
        async def test_method(self):
            return "async success"
        
        result = await test_method(client)
        assert result == "async success"

    @pytest.mark.asyncio
    async def test_async_method_handles_remote_protocol_error(self):
        """Test that async methods handle RemoteProtocolError and retry"""
        client = MockFolioClient()
        call_count = 0
        
        @handle_remote_protocol_error
        async def test_method(self):
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                raise httpx2.RemoteProtocolError("Async connection failed")
            return "async success after retry"
        
        # Mock the get_folio_http_client_async method to return a new async client
        mock_new_async_client = AsyncMock()
        mock_new_async_client.is_closed = False
        client.get_folio_http_client_async = Mock(return_value=mock_new_async_client)
        
        # Set up existing async client
        mock_existing_async_client = AsyncMock()
        mock_existing_async_client.is_closed = False
        client.async_httpx_client = mock_existing_async_client

        result = await test_method(client)
        
        # Should succeed after retry
        assert result == "async success after retry"
        assert call_count == 2
        
        # Should have closed old client and created new one
        mock_existing_async_client.aclose.assert_called_once()
        client.get_folio_http_client_async.assert_called_once()
    
    @pytest.mark.asyncio
    async def test_async_method_no_async_client_attribute(self):
        """Test async method when async_httpx_client attribute doesn't exist"""
        client = MockFolioClient()
        delattr(client, 'async_httpx_client')
        
        # Mock the get_folio_http_client_async method
        mock_new_async_client = AsyncMock()
        mock_new_async_client.is_closed = False
        client.get_folio_http_client_async = Mock(return_value=mock_new_async_client)

        @handle_remote_protocol_error
        async def test_method(self):
            raise httpx2.RemoteProtocolError("Connection failed")

        with pytest.raises(httpx2.RemoteProtocolError):
            await test_method(client)
        
        # Should create new client even without existing attribute
        client.get_folio_http_client_async.assert_called_once()

    @pytest.mark.asyncio
    async def test_async_method_client_already_closed(self):
        """Test async method when client is already closed"""
        client = MockFolioClient()
        client.async_httpx_client.is_closed = True
        
        # Mock the get_folio_http_client_async method
        mock_new_async_client = AsyncMock()
        mock_new_async_client.is_closed = False
        client.get_folio_http_client_async = Mock(return_value=mock_new_async_client)
        
        @handle_remote_protocol_error
        async def test_method(self):
            raise httpx2.RemoteProtocolError("Connection failed")
        
        with pytest.raises(httpx2.RemoteProtocolError):
            await test_method(client)
        
        # Should not try to close already closed client, but should create new one
        client.async_httpx_client.aclose.assert_not_called()
        client.get_folio_http_client_async.assert_called_once()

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

    def test_logging_on_error_sync(self):
        """Test that logging occurs when error is handled in sync method"""
        client = MockFolioClient()
        
        # Mock the get_folio_http_client method
        mock_new_client = Mock()
        mock_new_client.is_closed = False
        client.get_folio_http_client = Mock(return_value=mock_new_client)
        
        @handle_remote_protocol_error
        def test_method(self):
            raise httpx2.RemoteProtocolError("Test error")
        
        with patch('folioclient.decorators.logger.warning') as mock_log:
            with pytest.raises(httpx2.RemoteProtocolError):
                test_method(client)
            
            mock_log.assert_called_once_with(
                "Caught httpx2.RemoteProtocolError. Recreate httpx2.Client and retry."
            )

    @pytest.mark.asyncio
    async def test_logging_on_error_async(self):
        """Test that logging occurs when error is handled in async method"""
        client = MockFolioClient()
        
        # Mock the get_folio_http_client_async method
        mock_new_async_client = AsyncMock()
        mock_new_async_client.is_closed = False
        client.get_folio_http_client_async = Mock(return_value=mock_new_async_client)
        
        @handle_remote_protocol_error
        async def test_method(self):
            raise httpx2.RemoteProtocolError("Test error")
        
        with patch('folioclient.decorators.logger.warning') as mock_log:
            with pytest.raises(httpx2.RemoteProtocolError):
                await test_method(client)
            
            mock_log.assert_called_once_with(
                "Caught httpx2.RemoteProtocolError. Recreate httpx2.AsyncClient and retry."
            )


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


def test_handle_remote_protocol_error_missing_client_attr_sync():
    class FakeClient:
        def __init__(self, name):
            self.name = name
            self.is_closed = False

        def close(self):
            self.is_closed = True

    class C:
        def __init__(self):
            pass

        def get_folio_http_client(self):
            return FakeClient("new")

        @handle_remote_protocol_error
        def call(self):
            if not hasattr(self, "_called"):
                self._called = True
                raise httpx2.RemoteProtocolError("rp")
            return "ok"

    c = C()
    res = c.call()
    assert res == "ok"
    assert isinstance(c.httpx_client, FakeClient)


def test_handle_remote_protocol_error_closed_client_sync():
    class FakeClient:
        def __init__(self, name):
            self.name = name
            self.is_closed = True

        def close(self):
            self.is_closed = True

    class C:
        def __init__(self):
            self.httpx_client = FakeClient("old")

        def get_folio_http_client(self):
            return FakeClient("new")

        @handle_remote_protocol_error
        def call(self):
            if not hasattr(self, "_called"):
                self._called = True
                raise httpx2.RemoteProtocolError("rp")
            return "ok"

    c = C()
    res = c.call()
    assert res == "ok"
    assert isinstance(c.httpx_client, FakeClient)
    assert c.httpx_client.name == "new"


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


@pytest.mark.asyncio
async def test_handle_remote_protocol_error_missing_client_attr_async():
    class FakeAsyncClient:
        def __init__(self, name):
            self.name = name
            self.is_closed = False

        async def aclose(self):
            self.is_closed = True

    class C:
        def __init__(self):
            pass

        def get_folio_http_client_async(self):
            return FakeAsyncClient("new")

        @handle_remote_protocol_error
        async def call(self):
            if not hasattr(self, "_called"):
                self._called = True
                raise httpx2.RemoteProtocolError("rp")
            return "ok"

    c = C()
    res = await c.call()
    assert res == "ok"
    assert isinstance(c.async_httpx_client, FakeAsyncClient)


@pytest.mark.asyncio
async def test_handle_remote_protocol_error_closed_client_async():
    class FakeAsyncClient:
        def __init__(self, name, closed=False):
            self.name = name
            self.is_closed = closed

        async def aclose(self):
            self.is_closed = True

    class C:
        def __init__(self):
            self.async_httpx_client = FakeAsyncClient("old", closed=True)

        def get_folio_http_client_async(self):
            return FakeAsyncClient("new")

        @handle_remote_protocol_error
        async def call(self):
            if not hasattr(self, "_called"):
                self._called = True
                raise httpx2.RemoteProtocolError("rp")
            return "ok"

    c = C()
    res = await c.call()
    assert res == "ok"
    assert isinstance(c.async_httpx_client, FakeAsyncClient)
    assert c.async_httpx_client.name == "new"


def test_handle_remote_protocol_error_recreates_client_sync():
    class FakeClient:
        def __init__(self, name):
            self.name = name
            self.closed = False
            self.is_closed = False

        def close(self):
            self.closed = True
            self.is_closed = True

    class C:
        def __init__(self):
            self.httpx_client = FakeClient("a")

        def get_folio_http_client(self):
            return FakeClient("new")

        @handle_remote_protocol_error
        def call(self):
            if not hasattr(self, "_called"):
                self._called = True
                raise httpx2.RemoteProtocolError("rp")
            return "ok"

    c = C()
    res = c.call()
    assert res == "ok"
    assert isinstance(c.httpx_client, FakeClient)
    assert c.httpx_client.name == "new"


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


