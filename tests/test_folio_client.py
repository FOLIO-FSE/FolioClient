import json
import pytest
from contextlib import contextmanager
from httpx2 import HTTPError, UnsupportedProtocol
from unittest.mock import Mock, patch, MagicMock, AsyncMock
from urllib.parse import urljoin
import httpx2

# Import shared test utilities
from .test_utils import folio_auth_patcher

# Now safe to import FolioClient 
from folioclient.FolioClient import FolioClient

# Import all FOLIO exceptions used in tests
from folioclient.exceptions import (
    FolioClientClosed,
)


def test_first():
    with pytest.raises(UnsupportedProtocol):
        FolioClient("", "", "", "")


""" def test_backwards():
    folio = FolioClient(
        "", "", "", ""
    )
    yaml = folio.get_latest_from_github(
        "folio-org", "mod-notes", "src/main/resources/swagger.api/schemas/note.yaml"
    )
    assert yaml["note"]["properties"] """


def test_get_notes_yaml_schema():
    yaml = FolioClient.get_latest_from_github(
        "folio-org", "mod-notes", "src/main/resources/swagger.api/schemas/note.yaml"
    )
    assert yaml["note"]["properties"]


def test_get_json_schema():
    json = FolioClient.get_latest_from_github(
        "folio-org", "mod-user-import", "ramls/schemas/userdataimport.json"
    )
    assert json["properties"]


def test_get_latest_from_github_returns_none_when_failing():
    with pytest.raises(HTTPError):
        FolioClient.get_latest_from_github("branchedelac", "tati", "myfile.json")


def test_get_latest_from_github_returns_file_1():
    schema = FolioClient.get_latest_from_github(
        "folio-org",
        "mod-source-record-manager",
        "/mod-source-record-manager-server/src/main/resources/rules/marc_holdings_rules.json",
    )
    assert schema is not None
    assert schema.get("001", None) is not None


def test_get_latest_from_github_returns_file_orgs_has_no_releases():
    with pytest.raises(HTTPError):
        FolioClient.get_latest_from_github(
            "folio-org",
            "acq-models",
            "/mod-orgs/schemas/organization.json",
        )


@patch.object(FolioClient, '_initial_ecs_check')
def test_folio_client_initialization_with_valid_url(mock_ecs_check):
    with folio_auth_patcher():
        fc = FolioClient("https://example.com", "tenant", "user", "pass")
        assert fc.gateway_url == "https://example.com"
        assert fc.username == "user"


def test_folio_client_initialization_with_invalid_protocol():
    with pytest.raises(UnsupportedProtocol):
        FolioClient("ftp://example.com", "tenant", "user", "pass")


@patch.object(FolioClient, '_initial_ecs_check')
def test_tenant_id_property_getter(mock_ecs_check):
    with folio_auth_patcher() as mock_folio_auth:
        mock_auth_instance = Mock()
        mock_auth_instance.tenant_id = "original_tenant"
        mock_folio_auth.return_value = mock_auth_instance
        
        fc = FolioClient("https://example.com", "original_tenant", "user", "pass")
        assert fc.tenant_id == "original_tenant"


@patch.object(FolioClient, '_initial_ecs_check')
def test_tenant_id_property_basic_functionality(mock_ecs_check):
    """Test basic tenant_id property functionality without ECS restrictions"""
    with folio_auth_patcher() as mock_folio_auth:
        mock_auth_instance = Mock()
        mock_auth_instance.tenant_id = "test_tenant"
        mock_folio_auth.return_value = mock_auth_instance
    
        fc = FolioClient("https://example.com", "test_tenant", "user", "pass")
        
        # Test getter
        assert fc.tenant_id == "test_tenant"
        
        # Test setter (should update the folio_auth.tenant_id)
        fc.tenant_id = "new_tenant"
        # The setter should update the folio_auth.tenant_id, which should be reflected in the getter
        assert fc.folio_auth.tenant_id == "new_tenant"
        # Also verify getter works correctly
        assert fc.tenant_id == "new_tenant"


@patch.object(FolioClient, '_initial_ecs_check')
def test_okapi_headers_contain_required_fields(mock_ecs_check):
    with folio_auth_patcher() as mock_folio_auth:
        mock_auth_instance = Mock()
        mock_auth_instance.tenant_id = "test_tenant"
        mock_auth_instance.folio_auth_token = "mock_token"
        mock_folio_auth.return_value = mock_auth_instance
        
        fc = FolioClient("https://example.com", "test_tenant", "user", "pass")
        # The `okapi_headers` property is deprecated — capture the warning and
        # validate both the message and the returned headers content.
        with pytest.warns(DeprecationWarning) as record:
            headers = fc.okapi_headers
        # Ensure a single DeprecationWarning was raised with the expected text
        assert len(record) == 1
        assert "FolioClient.okapi_headers is deprecated. Use folio_headers instead." in str(record[0].message)

        assert "content-type" in headers
        assert headers["content-type"] == "application/json"
        assert "x-okapi-token" in headers


@patch.object(FolioClient, '_initial_ecs_check')
def test_folio_headers_contain_required_fields(mock_ecs_check):
    with folio_auth_patcher() as mock_folio_auth:
        mock_auth_instance = Mock()
        mock_auth_instance.tenant_id = "test_tenant"
        mock_auth_instance.folio_auth_token = "mock_token"
        mock_folio_auth.return_value = mock_auth_instance
        
        fc = FolioClient("https://example.com", "test_tenant", "user", "pass")
        headers = fc.folio_headers
        assert "content-type" in headers


@patch.object(FolioClient, '_initial_ecs_check')
def test_is_closed_property_initially_false(mock_ecs_check):
    with folio_auth_patcher() as mock_folio_auth:
        mock_auth_instance = Mock()
        mock_folio_auth.return_value = mock_auth_instance
        
        fc = FolioClient("https://example.com", "tenant", "user", "pass")
        assert fc.is_closed is False


@patch.object(FolioClient, '_initial_ecs_check')
def test_ssl_verify_default_true(mock_ecs_check):
    with folio_auth_patcher() as mock_folio_auth:
        mock_auth_instance = Mock()
        mock_folio_auth.return_value = mock_auth_instance
        
        fc = FolioClient("https://example.com", "tenant", "user", "pass")
        assert fc.ssl_verify is True


@patch.object(FolioClient, '_initial_ecs_check')
def test_ssl_verify_can_be_set_false(mock_ecs_check):
    with folio_auth_patcher() as mock_folio_auth:
        mock_auth_instance = Mock()
        mock_folio_auth.return_value = mock_auth_instance

        fc = FolioClient("https://example.com", "tenant", "user", "pass", ssl_verify=False)
        assert fc.ssl_verify is False


@patch.object(FolioClient, '_initial_ecs_check')
def test_gateway_url_property(mock_ecs_check):
    with folio_auth_patcher() as mock_folio_auth:
        mock_auth_instance = Mock()
        mock_folio_auth.return_value = mock_auth_instance
        
        fc = FolioClient("https://example.com", "tenant", "user", "pass")
        assert fc.gateway_url == "https://example.com"


@patch.object(FolioClient, '_initial_ecs_check')
def test_okapi_url_property_same_as_gateway_url(mock_ecs_check):
    with folio_auth_patcher() as mock_folio_auth:
        mock_auth_instance = Mock()
        mock_folio_auth.return_value = mock_auth_instance
        
        fc = FolioClient("https://example.com", "tenant", "user", "pass")
        # The `okapi_url` property is deprecated — capture the warning and
        # validate the message and returned value.
        with pytest.warns(DeprecationWarning) as record:
            assert fc.okapi_url == fc.gateway_url
        assert len(record) == 1
        assert "FolioClient.okapi_url is deprecated. Use gateway_url instead." in str(record[0].message)


@patch.object(FolioClient, '_initial_ecs_check')
def test_close_sets_is_closed_true(mock_ecs_check):
    with folio_auth_patcher() as mock_folio_auth:
        mock_auth_instance = Mock()
        mock_folio_auth.return_value = mock_auth_instance
        
        fc = FolioClient("https://example.com", "tenant", "user", "pass")
        
        # Mock the httpx2 client to avoid network calls
        mock_httpx_client = Mock()
        mock_response = Mock()
        mock_response.raise_for_status.return_value = None
        mock_httpx_client.post.return_value = mock_response
        mock_httpx_client.is_closed = False
        fc.httpx_client = mock_httpx_client
        
        fc.close()
        assert fc.is_closed is True


@patch.object(FolioClient, '_initial_ecs_check')
def test_logout_is_alias_for_close(mock_ecs_check):
    with folio_auth_patcher() as mock_folio_auth:
        mock_auth_instance = Mock()
        mock_folio_auth.return_value = mock_auth_instance
        
        fc = FolioClient("https://example.com", "tenant", "user", "pass")
        # Initialize without context manager to avoid automatic closure
        fc.is_closed = False
        
        # Mock httpx2 client and its post method to avoid network calls
        mock_httpx_client = Mock()
        mock_response = Mock()
        mock_response.raise_for_status.return_value = None
        mock_httpx_client.post.return_value = mock_response
        mock_httpx_client.is_closed = False
        fc.httpx_client = mock_httpx_client
        
        # Test that logout() calls close()
        with patch.object(fc, 'close', wraps=fc.close) as mock_close:
            fc.logout()
            mock_close.assert_called_once()


@patch.object(FolioClient, '_initial_ecs_check')
def test_operations_on_closed_client_raise_exception(mock_ecs_check):
    with folio_auth_patcher() as mock_folio_auth:
        mock_auth_instance = Mock()
        mock_folio_auth.return_value = mock_auth_instance
        
        fc = FolioClient("https://example.com", "tenant", "user", "pass")
        # Manually set the client as closed
        fc.is_closed = True
        
        # Now test that operations on closed client raise exception
        with pytest.raises(FolioClientClosed):
            _ = fc.folio_headers  # This should raise an exception


def test_context_manager_closes_client():
    with folio_auth_patcher() as mock_folio_auth:
        mock_auth_instance = Mock()
        mock_folio_auth.return_value = mock_auth_instance
        
        with patch.object(FolioClient, '_initial_ecs_check'):
            with FolioClient("https://example.com", "tenant", "user", "pass") as fc:
                # Mock the httpx2 client to avoid network calls
                mock_httpx_client = Mock()
                mock_httpx_client.is_closed = False
                fc.httpx_client = mock_httpx_client

                assert fc.is_closed is False
            # After exiting the context, it should be closed
            assert fc.is_closed is True


@patch.object(FolioClient, '_initial_ecs_check')
def test_context_manager_logs_out_on_exit(mock_ecs_check):
    with folio_auth_patcher():
        calls = []

        mock_logout_response = Mock()
        mock_logout_response.raise_for_status.return_value = None

        mock_httpx_client = Mock()
        mock_httpx_client.is_closed = False
        mock_httpx_client.post.side_effect = lambda *a, **kw: (
            calls.append("post") or mock_logout_response
        )
        mock_httpx_client.close = Mock()

        logout_url = urljoin("https://example.com", "authn/logout")

        with patch.object(FolioClient, 'get_folio_http_client', return_value=mock_httpx_client):
            with FolioClient("https://example.com", "tenant", "user", "pass") as fc:
                fc.folio_auth.reset_tenant_id = Mock(
                    side_effect=lambda: calls.append("reset_tenant_id")
                )

            # The tenant must be reset before logout so it targets the original tenant
            assert calls == ["reset_tenant_id", "post"]
            mock_httpx_client.post.assert_called_once_with(logout_url)
            mock_httpx_client.close.assert_called_once()


@patch.object(FolioClient, '_initial_ecs_check')
async def test_async_context_manager_resets_tenant_before_logout(mock_ecs_check):
    """In an ECS context the tenant may have been switched to a member tenant;
    __aexit__ must reset it to the original tenant *before* posting to logout."""
    with folio_auth_patcher():
        calls = []

        mock_logout_response = Mock()
        mock_logout_response.raise_for_status.return_value = None

        async def record_post(url, *args, **kwargs):
            calls.append("post")
            return mock_logout_response

        mock_async_client = MagicMock()
        mock_async_client.is_closed = False
        mock_async_client.post = AsyncMock(side_effect=record_post)
        mock_async_client.aclose = AsyncMock()

        mock_sync_client = Mock()
        mock_sync_client.is_closed = False

        logout_url = urljoin("https://example.com", "authn/logout")

        with patch.object(
            FolioClient, 'get_folio_http_client_async', return_value=mock_async_client
        ), patch.object(FolioClient, 'get_folio_http_client', return_value=mock_sync_client):
            async with FolioClient("https://example.com", "tenant", "user", "pass") as fc:
                fc.folio_auth.reset_tenant_id = Mock(
                    side_effect=lambda: calls.append("reset_tenant_id")
                )

            assert calls == ["reset_tenant_id", "post"]
            mock_async_client.post.assert_awaited_once_with(logout_url)
            mock_async_client.aclose.assert_awaited_once()
            mock_sync_client.close.assert_called_once()
            assert fc.is_closed is True


@pytest.mark.asyncio
async def test_async_context_manager_closes_client():
    with folio_auth_patcher() as mock_folio_auth:
        mock_auth_instance = Mock()
        mock_folio_auth.return_value = mock_auth_instance
        
        with patch.object(FolioClient, '_initial_ecs_check'):
            # Create an AsyncMock for the async httpx2 client
            async_mock_client = AsyncMock()
            async_mock_client.is_closed = False
            # Make post() return a plain mock response with a synchronous raise_for_status()
            mock_logout_response = Mock()
            mock_logout_response.raise_for_status.return_value = None
            async_mock_client.post.return_value = mock_logout_response
            
            with patch.object(FolioClient, 'get_folio_http_client_async', return_value=async_mock_client):
                async with FolioClient("https://example.com", "tenant", "user", "pass") as fc:
                    # Mock the httpx2 clients to avoid network calls
                    mock_httpx_client = Mock()
                    mock_httpx_client.is_closed = False
                    fc.httpx_client = mock_httpx_client

                    assert fc.is_closed is False
                # After exiting the async context, it should be closed
                assert fc.is_closed is True


@patch.object(FolioClient, '_initial_ecs_check')
def test_folio_headers_contain_basic_fields(mock_ecs_check):
    with folio_auth_patcher() as mock_folio_auth:
        mock_auth_instance = Mock()
        mock_auth_instance.tenant_id = "tenant"
        mock_auth_instance.folio_auth_token = "mock_token"
        mock_folio_auth.return_value = mock_auth_instance
        
        fc = FolioClient("https://example.com", "tenant", "user", "pass")
        headers = fc.folio_headers
        assert "content-type" in headers
        assert "x-okapi-token" in headers


@patch.object(FolioClient, '_initial_ecs_check')
def test_prepare_id_offset_query_handles_sortby_present(mock_ecs_check):
    with folio_auth_patcher() as mock_folio_auth:
        mock_auth_instance = Mock()
        mock_folio_auth.return_value = mock_auth_instance
        
        fc = FolioClient("https://example.com", "tenant", "user", "pass")
        query = fc.prepare_id_offset_query("cql.allRecords=1 sortBy id", fc.cql_all)
        assert "sortBy id" in query


@patch.object(FolioClient, '_initial_ecs_check')
def test_prepare_id_offset_query_handles_none(mock_ecs_check):
    with folio_auth_patcher() as mock_folio_auth:
        mock_auth_instance = Mock()
        mock_folio_auth.return_value = mock_auth_instance
        
        fc = FolioClient("https://example.com", "tenant", "user", "pass")
        query = fc.prepare_id_offset_query(None, fc.cql_all)
        assert query == "cql.allRecords=1 sortBy id"


@patch.object(FolioClient, '_initial_ecs_check')
def test_construct_query_parameters_builds_dict(mock_ecs_check):
    with folio_auth_patcher() as mock_folio_auth:
        mock_auth_instance = Mock()
        mock_folio_auth.return_value = mock_auth_instance
        
        fc = FolioClient("https://example.com", "tenant", "user", "pass")
        params = fc._construct_query_parameters(query="test", limit=50, extra="value")
        assert params["query"] == "test"
        assert params["limit"] == 50
        assert params["extra"] == "value"


@patch.object(FolioClient, '_initial_ecs_check')
def test_get_last_id_extracts_id_from_results(mock_ecs_check):
    with folio_auth_patcher() as mock_folio_auth:
        mock_auth_instance = Mock()
        mock_folio_auth.return_value = mock_auth_instance
        
        fc = FolioClient("https://example.com", "tenant", "user", "pass")
        results = [{"id": "123", "name": "test"}, {"id": "456", "name": "test2"}]
        last_id = fc.get_last_id(results)
        assert last_id == "456"


@patch.object(FolioClient, '_initial_ecs_check')
def test_get_last_id_returns_none_for_empty_results(mock_ecs_check):
    with folio_auth_patcher() as mock_folio_auth:
        mock_auth_instance = Mock()
        mock_folio_auth.return_value = mock_auth_instance
        
        fc = FolioClient("https://example.com", "tenant", "user", "pass")
        last_id = fc.get_last_id([])
        assert last_id is None


@patch.object(FolioClient, '_initial_ecs_check')
def test_get_folio_http_client_returns_client(mock_ecs_check):
    with folio_auth_patcher() as mock_folio_auth:
        mock_auth_instance = Mock()
        mock_folio_auth.return_value = mock_auth_instance
        
        fc = FolioClient("https://example.com", "tenant", "user", "pass")
        client = fc.get_folio_http_client()
        assert client is not None
        assert hasattr(client, "get")
        assert hasattr(client, "post")


@patch.object(FolioClient, '_initial_ecs_check')
def test_get_folio_http_client_async_returns_async_client(mock_ecs_check):
    with folio_auth_patcher() as mock_folio_auth:
        mock_auth_instance = Mock()
        mock_folio_auth.return_value = mock_auth_instance
        
        fc = FolioClient("https://example.com", "tenant", "user", "pass")
        async_client = fc.get_folio_http_client_async()
        assert async_client is not None
        assert hasattr(async_client, "get")
        assert hasattr(async_client, "post")


@patch.object(FolioClient, '_initial_ecs_check')
def test_folio_headers_update_handles_x_okapi_tenant(mock_ecs_check):
    """Ensure updating headers with x-okapi-tenant warns and updates tenant_id."""
    with folio_auth_patcher() as mock_folio_auth:
        mock_auth_instance = Mock()
        mock_auth_instance.tenant_id = "initial"
        mock_folio_auth.return_value = mock_auth_instance

        fc = FolioClient("https://example.com", "initial", "user", "pass")

        # Using mapping form
        with pytest.warns(DeprecationWarning):
            fc._folio_headers.update({"x-okapi-tenant": "new-tenant", "x-test": "v"})

        assert fc.tenant_id == "new-tenant"
        assert "x-okapi-tenant" not in fc._folio_headers
        assert fc._folio_headers.get("x-test") == "v"

        # Using kwargs form
        with pytest.warns(DeprecationWarning):
            fc._folio_headers.update(**{"x-okapi-tenant": "another-tenant"})

        assert fc.tenant_id == "another-tenant"


@patch.object(FolioClient, '_initial_ecs_check')
def test_logout_response_handler_branches(mock_ecs_check):
    """Exercise logout_response_handler exception handling for 404, other HTTP errors, and ConnectError."""
    with folio_auth_patcher() as mock_folio_auth:
        mock_auth_instance = Mock()
        mock_auth_instance.tenant_id = "t"
        mock_folio_auth.return_value = mock_auth_instance

        fc = FolioClient("https://example.com", "t", "user", "pass")

        # 404 HTTPStatusError path
        mock_resp_404 = Mock()
        mock_resp_404.status_code = 404
        err_404 = httpx2.HTTPStatusError("404", request=Mock(), response=mock_resp_404)
        mock_resp_404.raise_for_status.side_effect = err_404
        # Should not raise
        fc._logout_response_handler(mock_resp_404)

        # 500 HTTPStatusError path
        mock_resp_500 = Mock()
        mock_resp_500.status_code = 500
        mock_resp_500.text = "oops"
        err_500 = httpx2.HTTPStatusError("500", request=Mock(), response=mock_resp_500)
        mock_resp_500.raise_for_status.side_effect = err_500
        fc._logout_response_handler(mock_resp_500)

        # ConnectError path
        mock_conn = Mock()
        mock_conn.raise_for_status.side_effect = httpx2.ConnectError("nope")
        fc._logout_response_handler(mock_conn)


@patch.object(FolioClient, '_initial_ecs_check')
def test_current_user_fallbacks_and_failure(mock_ecs_check):
    """Test current_user primary path, fallback to /users, and final failure returning empty string."""
    with folio_auth_patcher() as mock_folio_auth:
        mock_auth_instance = Mock()
        mock_auth_instance.tenant_id = "t"
        mock_folio_auth.return_value = mock_auth_instance

        fc = FolioClient("https://example.com", "t", "user", "pass")

        # Primary path: _folio_get returns dict with id
        def primary(path, *args, **kwargs):
            if path.startswith("/bl-users"):
                return {"id": "abcd"}
            raise RuntimeError("unexpected")

        fc._folio_get = primary
        # cached_property stores value; ensure fresh instance usage by deleting attribute if present
        if hasattr(fc, "current_user"):
            delattr(fc, "current_user")
        assert fc.current_user == "abcd"

        # Fallback path: first call raises HTTPStatusError, second returns list
        def fallback(path, *args, **kwargs):
            if path.startswith("/bl-users"):
                raise httpx2.HTTPStatusError("no bl-users", request=Mock(), response=Mock())
            if path == "/users":
                return [{"id": "from-users"}]
            raise RuntimeError()

        fc2 = FolioClient("https://example.com", "t", "user", "pass")
        fc2._folio_get = fallback
        if hasattr(fc2, "current_user"):
            delattr(fc2, "current_user")
        assert fc2.current_user == "from-users"

        # Failure path: both attempts raise
        def failure(path, *args, **kwargs):
            raise Exception("fail")

        fc3 = FolioClient("https://example.com", "t", "user", "pass")
        fc3._folio_get = failure
        if hasattr(fc3, "current_user"):
            delattr(fc3, "current_user")
        assert fc3.current_user == ""


@patch.object(FolioClient, '_initial_ecs_check')
def test_service_points_cached_property(mock_ecs_check):
    """Test service_points uses the expected endpoint and caches the result."""
    with folio_auth_patcher() as mock_folio_auth:
        mock_auth_instance = Mock()
        mock_auth_instance.tenant_id = "t"
        mock_folio_auth.return_value = mock_auth_instance

        fc = FolioClient("https://example.com", "t", "user", "pass")
        expected = [{"id": "sp-1", "name": "Main Desk"}]

        with patch.object(fc, "folio_get_all", return_value=expected) as mock_get_all:
            assert fc.service_points == expected
            assert fc.service_points == expected

            mock_get_all.assert_called_once_with(
                "/service-points", "servicepoints", fc.cql_all, 1000
            )


def test_construct_timeout_merge_with_defaults(monkeypatch):
    """Test that _construct_timeout merges provided dict with TIMEOUT_CONFIG defaults."""
    # Temporarily set TIMEOUT_CONFIG in the FolioClient module
    import importlib
    fc_module = importlib.import_module("folioclient.FolioClient")
    monkeypatch.setattr(fc_module, "TIMEOUT_CONFIG", {"read": 11.0})

    # Provide a dict that overrides connect only
    t = fc_module.FolioClient._construct_timeout({"connect": 2.0})
    assert isinstance(t, httpx2.Timeout)
    # Provided value used, default read used
    assert t.connect == 2.0
    assert t.read == 11.0



def test_handle_delete_response_raises_httpx_exceptions():
    """Test that handle_delete_response raises httpx2 exceptions (not FOLIO exceptions)"""
    
    # Create a mock response that will raise an exception
    mock_response = Mock()
    mock_response.status_code = 500
    mock_response.text = "Internal Server Error"
    mock_response.raise_for_status.side_effect = httpx2.HTTPStatusError(
        "500 Internal Server Error", request=Mock(), response=mock_response
    )
    
    # The static method should raise httpx2 exceptions, not FOLIO exceptions
    # The calling method (folio_delete) has the @folio_errors decorator
    with pytest.raises(httpx2.HTTPStatusError):
        FolioClient.handle_delete_response(mock_response, "/test")


@pytest.mark.parametrize(
    "response, expected",
    [
        pytest.param(httpx2.Response(204), None, id="204"),
        pytest.param(httpx2.Response(200), None, id="200-empty"),
        pytest.param(httpx2.Response(200, json={"ok": 1}), {"ok": 1}, id="200-json"),
        pytest.param(httpx2.Response(404, text="Not found"), None, id="404-plain-text"),
        pytest.param(httpx2.Response(404), None, id="404-empty"),
        pytest.param(
            httpx2.Response(404, json={"errors": [{"message": "gone"}]}),
            {"errors": [{"message": "gone"}]},
            id="404-json",
        ),
    ],
)
def test_handle_delete_response_returns_json_or_none(response, expected):
    """A 404 is swallowed; the body is returned if it is JSON, otherwise None."""
    response.request = httpx2.Request("DELETE", "https://folio.test/things/1")
    assert FolioClient.handle_delete_response(response, "/things/1") == expected


@pytest.mark.parametrize("status", [400, 401, 403, 409, 500, 502])
def test_handle_delete_response_still_raises_other_errors(status):
    response = httpx2.Response(status, text="nope")
    response.request = httpx2.Request("DELETE", "https://folio.test/things/1")
    with pytest.raises(httpx2.HTTPStatusError):
        FolioClient.handle_delete_response(response, "/things/1")


def test_handle_delete_response_logs_404_as_warning(caplog):
    response = httpx2.Response(404, text="Not found")
    response.request = httpx2.Request("DELETE", "https://folio.test/things/1")
    with caplog.at_level("WARNING", logger="FolioClient"):
        FolioClient.handle_delete_response(response, "/things/1")
    assert any("Resource not found: /things/1" in r.message for r in caplog.records)


@patch('httpx2.get')
def test_github_methods_raise_httpx_exceptions(mock_httpx_get):
    """Test that GitHub-related methods raise standard httpx2 exceptions"""
    
    # Mock httpx2.get to raise an exception
    mock_response = Mock()
    mock_response.status_code = 404
    mock_response.text = "Not Found"
    mock_httpx_get.return_value.raise_for_status.side_effect = httpx2.HTTPStatusError(
        "404 Not Found", request=Mock(), response=mock_response
    )
    
    with pytest.raises(httpx2.HTTPStatusError):
        FolioClient.get_latest_from_github("owner", "repo", "file.json")


def test_timeout_configuration():
    """Test various timeout configuration options"""
    
    # Test with float timeout
    with folio_auth_patcher():
        client = FolioClient(
            "https://test.example.com",
            "test_tenant",
            "test_user",
            "test_pass",
            timeout=60.0
        )

        timeout_obj = client.folio_parameters.timeout
        assert isinstance(timeout_obj, httpx2.Timeout)
        assert timeout_obj.connect == 60.0
        assert timeout_obj.read == 60.0
        assert timeout_obj.write == 60.0
        assert timeout_obj.pool == 60.0


def test_timeout_configuration_dict():
    """Test timeout configuration with dictionary"""
    
    timeout_config = {
        "connect": 10.0,
        "read": 120.0,
        "write": 30.0,
        "pool": 5.0
    }
    
    with folio_auth_patcher():
        client = FolioClient(
            "https://test.example.com",
            "test_tenant",
            "test_user",
            "test_pass",
            timeout=timeout_config
        )
        
        timeout_obj = client.folio_parameters.timeout
        assert isinstance(timeout_obj, httpx2.Timeout)
        assert timeout_obj.connect == 10.0
        assert timeout_obj.read == 120.0
        assert timeout_obj.write == 30.0
        assert timeout_obj.pool == 5.0


def test_timeout_configuration_httpx_object():
    """Test timeout configuration with httpx2.Timeout object"""
    
    timeout_obj = httpx2.Timeout(connect=15.0, read=45.0, write=25.0, pool=8.0)
    
    with folio_auth_patcher():
        client = FolioClient(
            "https://test.example.com",
            "test_tenant",
            "test_user",
            "test_pass",
            timeout=timeout_obj
        )
        
        client_timeout = client.folio_parameters.timeout
        assert client_timeout is timeout_obj
        assert client_timeout.connect == 15.0
        assert client_timeout.read == 45.0
        assert client_timeout.write == 25.0
        assert client_timeout.pool == 8.0


def test_timeout_configuration_none():
    """Test timeout configuration with None (should use global config)"""
    
    with folio_auth_patcher():
        client = FolioClient(
            "https://test.example.com",
            "test_tenant",
            "test_user",
            "test_pass",
            timeout=None
        )

        timeout_obj = client.folio_parameters.timeout
        # When no environment variables are set, should return Timeout(timeout=None)
        # This ensures httpx2 always gets a proper Timeout object with default behavior
        assert timeout_obj is not None
        assert timeout_obj.connect is None
        assert timeout_obj.read is None
        assert timeout_obj.write is None
        assert timeout_obj.pool is None


    @patch.object(FolioClient, '_initial_ecs_check')
    def test_validate_client_open_behavior(mock_ecs_check):
        """Validate that validate_client_open() raises when client is closed and is a no-op when open."""
        with folio_auth_patcher() as mock_folio_auth:
            mock_auth_instance = Mock()
            mock_folio_auth.return_value = mock_auth_instance

            fc = FolioClient("https://example.com", "tenant", "user", "pass")

            # Should be no-op when client is open
            fc.is_closed = False
            # Should not raise
            fc.validate_client_open()

            # When closed, should raise FolioClientClosed
            fc.is_closed = True
            with pytest.raises(FolioClientClosed):
                fc.validate_client_open()


def test_http_client_creation_with_timeout():
    """Test that HTTP clients are created with correct timeout configuration"""
    
    timeout_config = {
        "connect": 15.0,
        "read": 180.0,
        "write": 45.0,
        "pool": 12.0
    }
    
    with folio_auth_patcher():
        client = FolioClient(
            "https://test.example.com",
            "test_tenant",
            "test_user",
            "test_pass",
            timeout=timeout_config
        )
        
        # Test sync client creation
        sync_client = client.get_folio_http_client()
        assert isinstance(sync_client.timeout, httpx2.Timeout)
        assert sync_client.timeout.connect == 15.0
        assert sync_client.timeout.read == 180.0
        assert sync_client.timeout.write == 45.0
        assert sync_client.timeout.pool == 12.0
        
        # Test async client creation
        async_client = client.get_folio_http_client_async()
        assert isinstance(async_client.timeout, httpx2.Timeout)
        assert async_client.timeout.connect == 15.0
        assert async_client.timeout.read == 180.0
        assert async_client.timeout.write == 45.0
        assert async_client.timeout.pool == 12.0


def test_http_client_creation_with_no_timeout():
    """Test that HTTP clients are created with no timeout by default"""
    
    with folio_auth_patcher():
        client = FolioClient(
            "https://test.example.com",
            "test_tenant",
            "test_user",
            "test_pass"
            # No timeout parameter provided
        )
        
        # Test sync client creation
        sync_client = client.get_folio_http_client()
        # httpx2 creates a default Timeout object when None is passed
        assert isinstance(sync_client.timeout, httpx2.Timeout)
        # All individual timeout values should be None (unlimited)
        assert sync_client.timeout.connect is None
        assert sync_client.timeout.read is None
        assert sync_client.timeout.write is None
        assert sync_client.timeout.pool is None
        
        # Test async client creation
        async_client = client.get_folio_http_client_async()
        assert isinstance(async_client.timeout, httpx2.Timeout)
        assert async_client.timeout.connect is None
        assert async_client.timeout.read is None
        assert async_client.timeout.write is None
        assert async_client.timeout.pool is None


class TestPreparePayload:
    """Tests for the prepare_payload helper function."""

    def test_prepare_payload_with_dict(self):
        """Test that prepare_payload correctly encodes a dictionary to JSON bytes."""
        from folioclient.FolioClient import prepare_payload
        
        payload = {"key": "value", "number": 42}
        result = prepare_payload(payload)
        
        assert isinstance(result, bytes)
        # Verify the JSON is valid by decoding
        decoded = json.loads(result)
        assert decoded == payload

    def test_prepare_payload_with_string(self):
        """Test that prepare_payload correctly encodes a string to bytes."""
        from folioclient.FolioClient import prepare_payload
        
        payload = '{"key": "value"}'
        result = prepare_payload(payload)
        
        assert isinstance(result, bytes)
        assert result == payload.encode("utf-8")

    def test_prepare_payload_with_invalid_type(self):
        """Test that prepare_payload raises TypeError for invalid input types."""
        from folioclient.FolioClient import prepare_payload
        
        with pytest.raises(TypeError, match="Payload must be a dictionary or a string"):
            prepare_payload([1, 2, 3])
        
        with pytest.raises(TypeError, match="Payload must be a dictionary or a string"):
            prepare_payload(42)
        
        with pytest.raises(TypeError, match="Payload must be a dictionary or a string"):
            prepare_payload(None)

    def test_prepare_payload_uses_orjson_when_available(self):
        """Test that prepare_payload uses orjson when available for dicts."""
        from folioclient.FolioClient import prepare_payload, _HAS_ORJSON
        
        payload = {"key": "value", "nested": {"data": [1, 2, 3]}}
        result = prepare_payload(payload)
        
        # Result should always be valid JSON bytes
        assert isinstance(result, bytes)
        decoded = json.loads(result)
        assert decoded == payload
        
        # If orjson is available, verify the module can be imported
        if _HAS_ORJSON:
            import orjson
            # orjson.dumps returns bytes directly
            orjson_result = orjson.dumps(payload)
            assert isinstance(orjson_result, bytes)

    def test_prepare_payload_with_unicode_string(self):
        """Test that prepare_payload correctly handles unicode strings."""
        from folioclient.FolioClient import prepare_payload
        
        payload = '{"name": "Müller", "emoji": "🎉"}'
        result = prepare_payload(payload)
        
        assert isinstance(result, bytes)
        assert result == payload.encode("utf-8")

    def test_prepare_payload_with_unicode_dict(self):
        """Test that prepare_payload correctly handles dicts with unicode values."""
        from folioclient.FolioClient import prepare_payload
        
        payload = {"name": "Müller", "emoji": "🎉", "chinese": "你好"}
        result = prepare_payload(payload)
        
        assert isinstance(result, bytes)
        # Verify the JSON is valid and preserves unicode
        decoded = json.loads(result)
        assert decoded == payload


@patch.object(FolioClient, '_initial_ecs_check')
class TestPostPutPayloadTypes:
    """Tests for folio_post and folio_put with different payload types."""

    def test_folio_post_with_dict_payload(self, mock_ecs_check):
        """Test that folio_post works with dict payload."""
        with folio_auth_patcher() as mock_folio_auth:
            mock_auth_instance = Mock()
            mock_auth_instance.tenant_id = "test_tenant"
            mock_folio_auth.return_value = mock_auth_instance
            
            with patch.object(FolioClient, 'get_folio_http_client') as mock_get_client:
                # Mock the httpx2 client with context manager support
                mock_client = MagicMock()
                mock_response = Mock()
                mock_response.status_code = 201
                mock_response.json.return_value = {"id": "123", "name": "test"}
                mock_response.content = b'{"id": "123", "name": "test"}'
                mock_response.raise_for_status.return_value = None
                mock_client.post.return_value = mock_response
                mock_client.is_closed = False
                mock_client.__enter__.return_value = mock_client
                mock_client.__exit__.return_value = False
                mock_get_client.return_value = mock_client
                
                fc = FolioClient("https://example.com", "test_tenant", "user", "pass")
                
                payload = {"name": "test", "value": 42}
                result = fc.folio_post("/test", payload)
                
                # Verify the call was made with bytes content
                mock_client.post.assert_called_once()
                call_args = mock_client.post.call_args
                assert call_args[0][0] == "test"
                assert isinstance(call_args[1]["content"], bytes)
                assert result == {"id": "123", "name": "test"}

    def test_folio_post_with_string_payload(self, mock_ecs_check):
        """Test that folio_post works with JSON string payload."""
        with folio_auth_patcher() as mock_folio_auth:
            mock_auth_instance = Mock()
            mock_auth_instance.tenant_id = "test_tenant"
            mock_folio_auth.return_value = mock_auth_instance
            
            with patch.object(FolioClient, 'get_folio_http_client') as mock_get_client:
                # Mock the httpx2 client with context manager support
                mock_client = MagicMock()
                mock_response = Mock()
                mock_response.status_code = 201
                mock_response.json.return_value = {"id": "456", "status": "created"}
                mock_response.content = b'{"id": "456", "status": "created"}'
                mock_response.raise_for_status.return_value = None
                mock_client.post.return_value = mock_response
                mock_client.is_closed = False
                mock_client.__enter__.return_value = mock_client
                mock_client.__exit__.return_value = False
                mock_get_client.return_value = mock_client
                
                fc = FolioClient("https://example.com", "test_tenant", "user", "pass")
                
                payload = '{"name": "test", "value": 42}'
                result = fc.folio_post("/test", payload)
                
                # Verify the call was made with bytes content
                mock_client.post.assert_called_once()
                call_args = mock_client.post.call_args
                assert isinstance(call_args[1]["content"], bytes)
                assert call_args[1]["content"] == payload.encode("utf-8")
                assert result == {"id": "456", "status": "created"}

    def test_folio_put_with_dict_payload(self, mock_ecs_check):
        """Test that folio_put works with dict payload."""
        with folio_auth_patcher() as mock_folio_auth:
            mock_auth_instance = Mock()
            mock_auth_instance.tenant_id = "test_tenant"
            mock_folio_auth.return_value = mock_auth_instance
            
            with patch.object(FolioClient, 'get_folio_http_client') as mock_get_client:
                # Mock the httpx2 client with context manager support
                mock_client = MagicMock()
                mock_response = Mock()
                mock_response.status_code = 204
                mock_response.json.return_value = None
                mock_response.content = b''
                mock_response.raise_for_status.return_value = None
                mock_client.put.return_value = mock_response
                mock_client.is_closed = False
                mock_client.__enter__.return_value = mock_client
                mock_client.__exit__.return_value = False
                mock_get_client.return_value = mock_client
                
                fc = FolioClient("https://example.com", "test_tenant", "user", "pass")
                
                payload = {"id": "123", "name": "updated"}
                result = fc.folio_put("/test/123", payload)
                
                # Verify the call was made with bytes content
                mock_client.put.assert_called_once()
                call_args = mock_client.put.call_args
                assert call_args[0][0] == "test/123"
                assert isinstance(call_args[1]["content"], bytes)

    def test_folio_put_with_string_payload(self, mock_ecs_check):
        """Test that folio_put works with JSON string payload."""
        with folio_auth_patcher() as mock_folio_auth:
            mock_auth_instance = Mock()
            mock_auth_instance.tenant_id = "test_tenant"
            mock_folio_auth.return_value = mock_auth_instance
            
            with patch.object(FolioClient, 'get_folio_http_client') as mock_get_client:
                # Mock the httpx2 client with context manager support
                mock_client = MagicMock()
                mock_response = Mock()
                mock_response.status_code = 204
                mock_response.json.return_value = None
                mock_response.content = b''
                mock_response.raise_for_status.return_value = None
                mock_client.put.return_value = mock_response
                mock_client.is_closed = False
                mock_client.__enter__.return_value = mock_client
                mock_client.__exit__.return_value = False
                mock_get_client.return_value = mock_client
                
                fc = FolioClient("https://example.com", "test_tenant", "user", "pass")
                
                payload = '{"id": "123", "name": "updated"}'
                result = fc.folio_put("/test/123", payload)
                
                # Verify the call was made with bytes content
                mock_client.put.assert_called_once()
                call_args = mock_client.put.call_args
                assert isinstance(call_args[1]["content"], bytes)
                assert call_args[1]["content"] == payload.encode("utf-8")

    @pytest.mark.asyncio
    async def test_folio_post_async_with_dict_payload(self, mock_ecs_check):
        """Test that folio_post_async works with dict payload."""
        with folio_auth_patcher() as mock_folio_auth:
            mock_auth_instance = Mock()
            mock_auth_instance.tenant_id = "test_tenant"
            mock_folio_auth.return_value = mock_auth_instance
            
            with patch.object(FolioClient, 'get_folio_http_client_async') as mock_get_client:
                # Mock the async httpx2 client with async context manager support
                mock_client = MagicMock()
                mock_response = Mock()
                mock_response.status_code = 201
                mock_response.json.return_value = {"id": "789", "async": True}
                mock_response.content = b'{"id": "789", "async": true}'
                mock_response.raise_for_status = Mock(return_value=None)
                mock_client.post = AsyncMock(return_value=mock_response)
                mock_client.is_closed = False
                mock_client.__aenter__ = AsyncMock(return_value=mock_client)
                mock_client.__aexit__ = AsyncMock(return_value=False)
                mock_get_client.return_value = mock_client
                
                fc = FolioClient("https://example.com", "test_tenant", "user", "pass")
                
                payload = {"name": "async_test", "value": 100}
                result = await fc.folio_post_async("/test", payload)
                
                # Verify the call was made with bytes content
                mock_client.post.assert_called_once()
                call_args = mock_client.post.call_args
                assert isinstance(call_args[1]["content"], bytes)
                assert result == {"id": "789", "async": True}

    @pytest.mark.asyncio
    async def test_folio_put_async_with_string_payload(self, mock_ecs_check):
        """Test that folio_put_async works with JSON string payload."""
        with folio_auth_patcher() as mock_folio_auth:
            mock_auth_instance = Mock()
            mock_auth_instance.tenant_id = "test_tenant"
            mock_folio_auth.return_value = mock_auth_instance
            
            with patch.object(FolioClient, 'get_folio_http_client_async') as mock_get_client:
                # Mock the async httpx2 client with async context manager support
                mock_client = MagicMock()
                mock_response = Mock()
                mock_response.status_code = 204
                mock_response.json.return_value = None
                mock_response.content = b''
                mock_response.raise_for_status = Mock(return_value=None)
                mock_client.put = AsyncMock(return_value=mock_response)
                mock_client.is_closed = False
                mock_client.__aenter__ = AsyncMock(return_value=mock_client)
                mock_client.__aexit__ = AsyncMock(return_value=False)
                mock_get_client.return_value = mock_client
                
                fc = FolioClient("https://example.com", "test_tenant", "user", "pass")
                
                payload = '{"id": "999", "name": "async_updated"}'
                result = await fc.folio_put_async("/test/999", payload)
                
                # Verify the call was made with bytes content
                mock_client.put.assert_called_once()
                call_args = mock_client.put.call_args
                assert isinstance(call_args[1]["content"], bytes)
                assert call_args[1]["content"] == payload.encode("utf-8")


@contextmanager
def _folio_client_with_mock_http(is_async=False):
    """Context manager yielding (fc, mock_client) with auth and the underlying
    httpx2 client mocked out, for exercising the folio_get/put/post/delete family."""
    with folio_auth_patcher() as mock_folio_auth:
        mock_auth_instance = Mock()
        mock_auth_instance.tenant_id = "test_tenant"
        mock_folio_auth.return_value = mock_auth_instance

        attr = 'get_folio_http_client_async' if is_async else 'get_folio_http_client'
        with patch.object(FolioClient, attr) as mock_get_client:
            mock_client = MagicMock()
            mock_client.is_closed = False
            if is_async:
                mock_client.__aenter__ = AsyncMock(return_value=mock_client)
                mock_client.__aexit__ = AsyncMock(return_value=False)
            else:
                mock_client.__enter__.return_value = mock_client
                mock_client.__exit__.return_value = False
            mock_get_client.return_value = mock_client

            fc = FolioClient("https://example.com", "test_tenant", "user", "pass")
            yield fc, mock_client


def _mock_response(status_code=200, json_value=None, content=b""):
    mock_response = Mock()
    mock_response.status_code = status_code
    mock_response.json.return_value = json_value
    mock_response.content = content
    mock_response.raise_for_status.return_value = None
    return mock_response


def _paged_responses(pages):
    """Return (calls, tracker); tracker records each call's (query_params, headers)
    and returns successive pages, then [] once `pages` is exhausted."""
    calls = []

    def tracker(path, key=None, query="", query_params=None, **kwargs):
        calls.append({"query_params": query_params, "headers": kwargs.get("headers")})
        idx = len(calls) - 1
        return pages[idx] if idx < len(pages) else []

    return calls, tracker


def _as_async(fn):
    async def wrapper(*args, **kwargs):
        return fn(*args, **kwargs)

    return wrapper


@patch.object(FolioClient, '_initial_ecs_check')
class TestCustomHeaders:
    """Tests for the custom `headers` kwarg supported by the folio_* methods."""

    def test_folio_get_forwards_custom_headers(self, mock_ecs_check):
        """Test that folio_get forwards a custom headers dict to the httpx2 client."""
        with _folio_client_with_mock_http() as (fc, mock_client):
            mock_client.get.return_value = _mock_response(
                json_value={"id": "1"}, content=b'{"id": "1"}'
            )

            custom_headers = {"X-Custom": "abc"}
            result = fc.folio_get("/test", headers=custom_headers)

            mock_client.get.assert_called_once()
            assert mock_client.get.call_args[1]["headers"] == custom_headers
            assert result == {"id": "1"}

    def test_folio_get_defaults_to_empty_headers(self, mock_ecs_check):
        """Test that folio_get sends an empty headers dict when none is provided."""
        with _folio_client_with_mock_http() as (fc, mock_client):
            mock_client.get.return_value = _mock_response(
                json_value={"id": "1"}, content=b'{"id": "1"}'
            )

            fc.folio_get("/test")

            assert mock_client.get.call_args[1]["headers"] == {}

    @pytest.mark.asyncio
    async def test_folio_get_async_forwards_custom_headers(self, mock_ecs_check):
        """Test that folio_get_async forwards a custom headers dict to the httpx2 client."""
        with _folio_client_with_mock_http(is_async=True) as (fc, mock_client):
            mock_client.get = AsyncMock(
                return_value=_mock_response(json_value={"id": "1"}, content=b'{"id": "1"}')
            )

            custom_headers = {"X-Custom": "abc"}
            result = await fc.folio_get_async("/test", headers=custom_headers)

            mock_client.get.assert_called_once()
            assert mock_client.get.call_args[1]["headers"] == custom_headers
            assert result == {"id": "1"}

    def test_folio_put_forwards_custom_headers(self, mock_ecs_check):
        """Test that folio_put forwards a custom headers dict to the httpx2 client."""
        with _folio_client_with_mock_http() as (fc, mock_client):
            mock_client.put.return_value = _mock_response(status_code=204)

            custom_headers = {"X-Custom": "abc"}
            fc.folio_put("/test/123", {"id": "123"}, headers=custom_headers)

            mock_client.put.assert_called_once()
            assert mock_client.put.call_args[1]["headers"] == custom_headers

    @pytest.mark.asyncio
    async def test_folio_put_async_forwards_custom_headers(self, mock_ecs_check):
        """Test that folio_put_async forwards a custom headers dict to the httpx2 client."""
        with _folio_client_with_mock_http(is_async=True) as (fc, mock_client):
            mock_client.put = AsyncMock(return_value=_mock_response(status_code=204))

            custom_headers = {"X-Custom": "abc"}
            await fc.folio_put_async("/test/123", {"id": "123"}, headers=custom_headers)

            mock_client.put.assert_called_once()
            assert mock_client.put.call_args[1]["headers"] == custom_headers

    def test_folio_post_forwards_custom_headers(self, mock_ecs_check):
        """Test that folio_post forwards a custom headers dict to the httpx2 client."""
        with _folio_client_with_mock_http() as (fc, mock_client):
            mock_client.post.return_value = _mock_response(
                status_code=201, json_value={"id": "123"}, content=b'{"id": "123"}'
            )

            custom_headers = {"X-Custom": "abc"}
            fc.folio_post("/test", {"name": "test"}, headers=custom_headers)

            mock_client.post.assert_called_once()
            assert mock_client.post.call_args[1]["headers"] == custom_headers

    @pytest.mark.asyncio
    async def test_folio_post_async_forwards_custom_headers(self, mock_ecs_check):
        """Test that folio_post_async forwards a custom headers dict to the httpx2 client."""
        with _folio_client_with_mock_http(is_async=True) as (fc, mock_client):
            mock_client.post = AsyncMock(
                return_value=_mock_response(
                    status_code=201, json_value={"id": "123"}, content=b'{"id": "123"}'
                )
            )

            custom_headers = {"X-Custom": "abc"}
            await fc.folio_post_async("/test", {"name": "test"}, headers=custom_headers)

            mock_client.post.assert_called_once()
            assert mock_client.post.call_args[1]["headers"] == custom_headers

    def test_folio_delete_forwards_custom_headers(self, mock_ecs_check):
        """Test that folio_delete forwards a custom headers dict to the httpx2 client."""
        with _folio_client_with_mock_http() as (fc, mock_client):
            mock_client.delete.return_value = _mock_response(status_code=204)

            custom_headers = {"X-Custom": "abc"}
            fc.folio_delete("/test/123", headers=custom_headers)

            mock_client.delete.assert_called_once()
            assert mock_client.delete.call_args[1]["headers"] == custom_headers

    @pytest.mark.asyncio
    async def test_folio_delete_async_forwards_custom_headers(self, mock_ecs_check):
        """Test that folio_delete_async forwards a custom headers dict to the httpx2 client."""
        with _folio_client_with_mock_http(is_async=True) as (fc, mock_client):
            mock_client.delete = AsyncMock(return_value=_mock_response(status_code=204))

            custom_headers = {"X-Custom": "abc"}
            await fc.folio_delete_async("/test/123", headers=custom_headers)

            mock_client.delete.assert_called_once()
            assert mock_client.delete.call_args[1]["headers"] == custom_headers

    def test_folio_get_all_applies_headers_to_every_page(self, mock_ecs_check):
        """Regression test: _folio_get_all must apply custom headers to the initial
        fetch and every loop-iteration fetch, and must
        never leak the headers dict into query_params."""
        with folio_auth_patcher():
            fc = FolioClient("https://example.com", "test_tenant", "user", "pass")
            calls, fc.folio_get = _paged_responses(
                [[{"id": "1"}, {"id": "2"}], [{"id": "3"}]]
            )
            custom_headers = {"X-Custom": "value"}

            results = list(
                fc._folio_get_all("/test", "items", "query", limit=2, no_cql=False,
                                   headers=custom_headers)
            )

            assert results == [{"id": "1"}, {"id": "2"}, {"id": "3"}]
            assert len(calls) == 2
            for call in calls:
                assert call["headers"] == custom_headers
                assert "headers" not in (call["query_params"] or {})

    @pytest.mark.asyncio
    async def test_folio_get_all_async_applies_headers_to_every_page(self, mock_ecs_check):
        """Async regression test for the _folio_get_all_async header-ordering bug."""
        with folio_auth_patcher():
            fc = FolioClient("https://example.com", "test_tenant", "user", "pass")
            calls, tracker = _paged_responses([[{"id": "1"}, {"id": "2"}], [{"id": "3"}]])
            fc.folio_get_async = _as_async(tracker)
            custom_headers = {"X-Custom": "value"}

            results = [
                item
                async for item in fc._folio_get_all_async(
                    "/test", "items", "query", limit=2, no_cql=False, headers=custom_headers
                )
            ]

            assert results == [{"id": "1"}, {"id": "2"}, {"id": "3"}]
            assert len(calls) == 2
            for call in calls:
                assert call["headers"] == custom_headers
                assert "headers" not in (call["query_params"] or {})

    def test_folio_get_all_by_id_offset_applies_headers_to_every_page(self, mock_ecs_check):
        """Regression-guard test: _folio_get_all_by_id_offset already applied headers
        correctly; lock in that behavior."""
        with folio_auth_patcher():
            fc = FolioClient("https://example.com", "test_tenant", "user", "pass")
            calls, fc.folio_get = _paged_responses(
                [[{"id": "1"}, {"id": "2"}], [{"id": "3"}]]
            )
            custom_headers = {"X-Custom": "value"}

            results = list(
                fc._folio_get_all_by_id_offset(
                    "/test", "items", "query", limit=2, no_cql=False, headers=custom_headers
                )
            )

            assert results == [{"id": "1"}, {"id": "2"}, {"id": "3"}]
            assert len(calls) == 2
            for call in calls:
                assert call["headers"] == custom_headers
                assert "headers" not in (call["query_params"] or {})

    @pytest.mark.asyncio
    async def test_folio_get_all_by_id_offset_async_applies_headers_to_every_page(
        self, mock_ecs_check
    ):
        """Async regression-guard test for _folio_get_all_by_id_offset_async."""
        with folio_auth_patcher():
            fc = FolioClient("https://example.com", "test_tenant", "user", "pass")
            calls, tracker = _paged_responses([[{"id": "1"}, {"id": "2"}], [{"id": "3"}]])
            fc.folio_get_async = _as_async(tracker)
            custom_headers = {"X-Custom": "value"}

            results = [
                item
                async for item in fc._folio_get_all_by_id_offset_async(
                    "/test", "items", "query", limit=2, no_cql=False, headers=custom_headers
                )
            ]

            assert results == [{"id": "1"}, {"id": "2"}, {"id": "3"}]
            assert len(calls) == 2
            for call in calls:
                assert call["headers"] == custom_headers
                assert "headers" not in (call["query_params"] or {})


ID_OFFSET = "_folio_get_all_by_id_offset"
OFFSET = "_folio_get_all"


@contextmanager
def _get_all_dispatch_spy(is_async):
    """Yield (fc, calls) with both pagination strategies replaced by spies that record
    (strategy_name, query) and yield nothing."""
    with folio_auth_patcher():
        fc = FolioClient("https://example.com", "test_tenant", "user", "pass")
        calls = []

        def make_spy(name):
            if is_async:
                async def spy(path, key, query, *args, **kwargs):
                    calls.append((name, query))
                    return
                    yield
            else:
                def spy(path, key, query, *args, **kwargs):
                    calls.append((name, query))
                    return iter([])
            return spy

        for name in (ID_OFFSET, OFFSET):
            attr = name + "_async" if is_async else name
            setattr(fc, attr, make_spy(attr))
        yield fc, calls


def _run_get_all(fc, **kwargs):
    return list(fc.folio_get_all("/test", "items", **kwargs))


async def _run_get_all_async(fc, **kwargs):
    return [item async for item in fc.folio_get_all_async("/test", "items", **kwargs)]


@patch.object(FolioClient, '_initial_ecs_check')
class TestGetAllStrategyDispatch:
    """folio_get_all / folio_get_all_async must pick the same pagination strategy:
    ID-offset when no query is given or the query sorts by id, plain offset otherwise."""

    def test_no_query_uses_id_offset(self, mock_ecs_check):
        with _get_all_dispatch_spy(is_async=False) as (fc, calls):
            _run_get_all(fc)
            assert calls == [(ID_OFFSET, f"{fc.cql_all} sortBy id")]

    @pytest.mark.asyncio
    async def test_no_query_uses_id_offset_async(self, mock_ecs_check):
        with _get_all_dispatch_spy(is_async=True) as (fc, calls):
            await _run_get_all_async(fc)
            assert calls == [(ID_OFFSET + "_async", f"{fc.cql_all} sortBy id")]

    def test_sort_by_id_query_uses_id_offset(self, mock_ecs_check):
        with _get_all_dispatch_spy(is_async=False) as (fc, calls):
            _run_get_all(fc, query="title=foo sortBy id")
            assert calls == [(ID_OFFSET, "title=foo sortBy id")]

    @pytest.mark.asyncio
    async def test_sort_by_id_query_uses_id_offset_async(self, mock_ecs_check):
        with _get_all_dispatch_spy(is_async=True) as (fc, calls):
            await _run_get_all_async(fc, query="title=foo sortBy id")
            assert calls == [(ID_OFFSET + "_async", "title=foo sortBy id")]

    def test_other_query_uses_offset(self, mock_ecs_check):
        with _get_all_dispatch_spy(is_async=False) as (fc, calls):
            _run_get_all(fc, query="title=foo")
            assert calls == [(OFFSET, "title=foo")]

    @pytest.mark.asyncio
    async def test_other_query_uses_offset_async(self, mock_ecs_check):
        with _get_all_dispatch_spy(is_async=True) as (fc, calls):
            await _run_get_all_async(fc, query="title=foo")
            assert calls == [(OFFSET + "_async", "title=foo")]

    def test_no_cql_uses_offset_even_with_sort_by_id(self, mock_ecs_check):
        with _get_all_dispatch_spy(is_async=False) as (fc, calls):
            _run_get_all(fc, query="x sortBy id", no_cql=True)
            assert [name for name, _ in calls] == [OFFSET]

    @pytest.mark.asyncio
    async def test_no_cql_uses_offset_even_with_sort_by_id_async(self, mock_ecs_check):
        with _get_all_dispatch_spy(is_async=True) as (fc, calls):
            await _run_get_all_async(fc, query="x sortBy id", no_cql=True)
            assert [name for name, _ in calls] == [OFFSET + "_async"]


# --- Schema fallback tests for mod-inventory-storage v30+ path changes ---


# Live GitHub tests: verify schema methods work against real mod-inventory-storage tags
class TestInventoryStorageSchemaLive:
    """Live tests that call get_instance_json_schema, get_holdings_schema, and
    get_item_schema against actual mod-inventory-storage releases on GitHub."""

    @patch.object(FolioClient, '_initial_ecs_check')
    def test_get_instance_json_schema_pre_v30(self, mock_ecs_check):
        """get_instance_json_schema succeeds with a pre-v30 module version."""
        with folio_auth_patcher():
            fc = FolioClient("https://example.com", "tenant", "user", "pass")
            fc.__dict__["module_versions"] = ["mod-inventory-storage-29.0.6"]
            schema = fc.get_instance_json_schema()
            assert schema is not None
            assert "properties" in schema
            _fully_resolve(schema)

    @patch.object(FolioClient, '_initial_ecs_check')
    def test_get_instance_json_schema_v30(self, mock_ecs_check):
        """get_instance_json_schema succeeds with v30 module version (fallback path)."""
        with folio_auth_patcher():
            fc = FolioClient("https://example.com", "tenant", "user", "pass")
            fc.__dict__["module_versions"] = ["mod-inventory-storage-30.0.0"]
            schema = fc.get_instance_json_schema()
            assert schema is not None
            assert "properties" in schema
            _fully_resolve(schema)

    @patch.object(FolioClient, '_initial_ecs_check')
    def test_get_holdings_schema_pre_v30(self, mock_ecs_check):
        """get_holdings_schema succeeds with a pre-v30 module version."""
        with folio_auth_patcher():
            fc = FolioClient("https://example.com", "tenant", "user", "pass")
            fc.__dict__["module_versions"] = ["mod-inventory-storage-29.0.6"]
            schema = fc.get_holdings_schema()
            assert schema is not None
            assert "properties" in schema
            _fully_resolve(schema)

    @patch.object(FolioClient, '_initial_ecs_check')
    def test_get_holdings_schema_v30(self, mock_ecs_check):
        """get_holdings_schema succeeds with v30 module version (fallback path)."""
        with folio_auth_patcher():
            fc = FolioClient("https://example.com", "tenant", "user", "pass")
            fc.__dict__["module_versions"] = ["mod-inventory-storage-30.0.0"]
            schema = fc.get_holdings_schema()
            assert schema is not None
            assert "properties" in schema
            _fully_resolve(schema)

    @patch.object(FolioClient, '_initial_ecs_check')
    def test_get_item_schema_pre_v30(self, mock_ecs_check):
        """get_item_schema succeeds with a pre-v30 module version."""
        with folio_auth_patcher():
            fc = FolioClient("https://example.com", "tenant", "user", "pass")
            fc.__dict__["module_versions"] = ["mod-inventory-storage-29.0.6"]
            schema = fc.get_item_schema()
            assert schema is not None
            assert "properties" in schema
            _fully_resolve(schema)

    @patch.object(FolioClient, '_initial_ecs_check')
    def test_get_item_schema_v30(self, mock_ecs_check):
        """get_item_schema succeeds with v30 module version (fallback path)."""
        with folio_auth_patcher():
            fc = FolioClient("https://example.com", "tenant", "user", "pass")
            fc.__dict__["module_versions"] = ["mod-inventory-storage-30.0.0"]
            schema = fc.get_item_schema()
            assert schema is not None
            assert "properties" in schema
            _fully_resolve(schema)


class TestGetInstanceJsonSchema:
    """Tests for get_instance_json_schema with 404 fallback to new path."""

    @patch.object(FolioClient, '_initial_ecs_check')
    def test_returns_schema_from_legacy_path(self, mock_ecs_check):
        """Primary path succeeds — no fallback needed."""
        with folio_auth_patcher():
            fc = FolioClient("https://example.com", "tenant", "user", "pass")
            schema = {"properties": {"id": {"type": "string"}}}

            with patch.object(fc, 'get_from_github', return_value=schema) as mock_get:
                result = fc.get_instance_json_schema()
                assert result == schema
                mock_get.assert_called_once_with(
                    "folio-org", "mod-inventory-storage", "/ramls/instance.json"
                )

    @patch.object(FolioClient, '_initial_ecs_check')
    def test_falls_back_to_new_path_on_404(self, mock_ecs_check):
        """Legacy path returns 404 — should fall back to v30 path."""
        with folio_auth_patcher():
            fc = FolioClient("https://example.com", "tenant", "user", "pass")
            schema = {"properties": {"id": {"type": "string"}}}

            mock_404 = Mock()
            mock_404.status_code = 404
            error_404 = httpx2.HTTPStatusError(
                "404 Not Found", request=Mock(), response=mock_404
            )

            with patch.object(
                fc, 'get_from_github', side_effect=[error_404, schema]
            ) as mock_get:
                result = fc.get_instance_json_schema()
                assert result == schema
                assert mock_get.call_count == 2
                mock_get.assert_called_with(
                    "folio-org",
                    "mod-inventory-storage",
                    "/ramls/schemas/instance-storage/instance.json",
                )

    @patch.object(FolioClient, '_initial_ecs_check')
    def test_raises_non_404_errors(self, mock_ecs_check):
        """Non-404 HTTP errors should propagate immediately."""
        with folio_auth_patcher():
            fc = FolioClient("https://example.com", "tenant", "user", "pass")

            mock_500 = Mock()
            mock_500.status_code = 500
            error_500 = httpx2.HTTPStatusError(
                "500 Server Error", request=Mock(), response=mock_500
            )

            with patch.object(fc, 'get_from_github', side_effect=error_500):
                with pytest.raises(httpx2.HTTPStatusError):
                    fc.get_instance_json_schema()


class TestGetHoldingsSchema:
    """Tests for get_holdings_schema with three-level 404 fallback."""

    @patch.object(FolioClient, '_initial_ecs_check')
    def test_returns_schema_from_first_path(self, mock_ecs_check):
        """First (legacy) path succeeds."""
        with folio_auth_patcher():
            fc = FolioClient("https://example.com", "tenant", "user", "pass")
            schema = {"properties": {"id": {"type": "string"}}}

            with patch.object(fc, 'get_from_github', return_value=schema) as mock_get:
                result = fc.get_holdings_schema()
                assert result == schema
                mock_get.assert_called_once_with(
                    "folio-org", "mod-inventory-storage", "/ramls/holdingsrecord.json"
                )

    @patch.object(FolioClient, '_initial_ecs_check')
    def test_falls_back_to_second_path_on_404(self, mock_ecs_check):
        """First path 404s — should try second (pre-v30 alternate) path."""
        with folio_auth_patcher():
            fc = FolioClient("https://example.com", "tenant", "user", "pass")
            schema = {"properties": {"id": {"type": "string"}}}

            mock_404 = Mock()
            mock_404.status_code = 404
            error_404 = httpx2.HTTPStatusError(
                "404 Not Found", request=Mock(), response=mock_404
            )

            with patch.object(
                fc, 'get_from_github', side_effect=[error_404, schema]
            ) as mock_get:
                result = fc.get_holdings_schema()
                assert result == schema
                assert mock_get.call_count == 2
                mock_get.assert_called_with(
                    "folio-org",
                    "mod-inventory-storage",
                    "/ramls/holdings-storage/holdingsRecord.json",
                )

    @patch.object(FolioClient, '_initial_ecs_check')
    def test_falls_back_to_third_path_on_double_404(self, mock_ecs_check):
        """First two paths 404 — should try third (v30) path."""
        with folio_auth_patcher():
            fc = FolioClient("https://example.com", "tenant", "user", "pass")
            schema = {"properties": {"id": {"type": "string"}}}

            mock_404 = Mock()
            mock_404.status_code = 404
            error_404 = httpx2.HTTPStatusError(
                "404 Not Found", request=Mock(), response=mock_404
            )

            with patch.object(
                fc, 'get_from_github', side_effect=[error_404, error_404, schema]
            ) as mock_get:
                result = fc.get_holdings_schema()
                assert result == schema
                assert mock_get.call_count == 3
                mock_get.assert_called_with(
                    "folio-org",
                    "mod-inventory-storage",
                    "/ramls/schemas/holdings-storage/holdingsRecord.json",
                )

    @patch.object(FolioClient, '_initial_ecs_check')
    def test_raises_non_404_from_first_path(self, mock_ecs_check):
        """Non-404 on first path should propagate."""
        with folio_auth_patcher():
            fc = FolioClient("https://example.com", "tenant", "user", "pass")

            mock_500 = Mock()
            mock_500.status_code = 500
            error_500 = httpx2.HTTPStatusError(
                "500 Server Error", request=Mock(), response=mock_500
            )

            with patch.object(fc, 'get_from_github', side_effect=error_500):
                with pytest.raises(httpx2.HTTPStatusError):
                    fc.get_holdings_schema()

    @patch.object(FolioClient, '_initial_ecs_check')
    def test_raises_non_404_from_second_path(self, mock_ecs_check):
        """404 on first path, non-404 on second path should propagate."""
        with folio_auth_patcher():
            fc = FolioClient("https://example.com", "tenant", "user", "pass")

            mock_404 = Mock()
            mock_404.status_code = 404
            error_404 = httpx2.HTTPStatusError(
                "404 Not Found", request=Mock(), response=mock_404
            )
            mock_500 = Mock()
            mock_500.status_code = 500
            error_500 = httpx2.HTTPStatusError(
                "500 Server Error", request=Mock(), response=mock_500
            )

            with patch.object(
                fc, 'get_from_github', side_effect=[error_404, error_500]
            ):
                with pytest.raises(httpx2.HTTPStatusError):
                    fc.get_holdings_schema()


class TestGetItemSchema:
    """Tests for get_item_schema with 404 fallback to new path."""

    @patch.object(FolioClient, '_initial_ecs_check')
    def test_returns_schema_from_legacy_path(self, mock_ecs_check):
        """Primary path succeeds — no fallback needed."""
        with folio_auth_patcher():
            fc = FolioClient("https://example.com", "tenant", "user", "pass")
            schema = {"properties": {"id": {"type": "string"}}}

            with patch.object(fc, 'get_from_github', return_value=schema) as mock_get:
                result = fc.get_item_schema()
                assert result == schema
                mock_get.assert_called_once_with(
                    "folio-org", "mod-inventory-storage", "/ramls/item.json"
                )

    @patch.object(FolioClient, '_initial_ecs_check')
    def test_falls_back_to_new_path_on_404(self, mock_ecs_check):
        """Legacy path returns 404 — should fall back to v30 path."""
        with folio_auth_patcher():
            fc = FolioClient("https://example.com", "tenant", "user", "pass")
            schema = {"properties": {"id": {"type": "string"}}}

            mock_404 = Mock()
            mock_404.status_code = 404
            error_404 = httpx2.HTTPStatusError(
                "404 Not Found", request=Mock(), response=mock_404
            )

            with patch.object(
                fc, 'get_from_github', side_effect=[error_404, schema]
            ) as mock_get:
                result = fc.get_item_schema()
                assert result == schema
                assert mock_get.call_count == 2
                mock_get.assert_called_with(
                    "folio-org",
                    "mod-inventory-storage",
                    "/ramls/schemas/item-storage/item.json",
                )

    @patch.object(FolioClient, '_initial_ecs_check')
    def test_raises_non_404_errors(self, mock_ecs_check):
        """Non-404 HTTP errors should propagate immediately."""
        with folio_auth_patcher():
            fc = FolioClient("https://example.com", "tenant", "user", "pass")

            mock_500 = Mock()
            mock_500.status_code = 500
            error_500 = httpx2.HTTPStatusError(
                "500 Server Error", request=Mock(), response=mock_500
            )

            with patch.object(fc, 'get_from_github', side_effect=error_500):
                with pytest.raises(httpx2.HTTPStatusError):
                    fc.get_item_schema()


class TestModuleVersionsFallback:
    """module_versions falls back to the entitlements API when the proxy endpoint fails."""

    @patch.object(FolioClient, '_initial_ecs_check')
    def test_module_versions_proxy_success(self, mock_ecs_check):
        with folio_auth_patcher():
            fc = FolioClient("https://example.com", "tenant", "user", "pass")
            with patch.object(
                fc, "folio_get", return_value=[{"id": "mod-a-1.0.0"}, {"id": "mod-b-2.0.0"}]
            ) as mock_get:
                assert fc.module_versions == ["mod-a-1.0.0", "mod-b-2.0.0"]
                mock_get.assert_called_once_with("/_/proxy/tenants/tenant/modules")

    @patch.object(FolioClient, '_initial_ecs_check')
    def test_module_versions_entitlements_fallback_includes_ui_modules(self, mock_ecs_check):
        applications = [
            {
                "modules": [{"id": "mod-users-19.0.0"}],
                "uiModules": [{"id": "folio_users-11.0.0"}],
            },
            {"modules": [{"id": "mod-inventory-1.0.0"}]},
        ]
        with folio_auth_patcher():
            fc = FolioClient("https://example.com", "tenant", "user", "pass")
            with patch.object(
                fc, "folio_get", side_effect=httpx2.HTTPError("403")
            ), patch.object(fc, "folio_get_all", return_value=iter(applications)) as mock_get_all:
                assert fc.module_versions == [
                    "mod-users-19.0.0",
                    "folio_users-11.0.0",
                    "mod-inventory-1.0.0",
                ]
                mock_get_all.assert_called_once_with(
                    "/entitlements/tenant/applications",
                    "applicationDescriptors",
                    limit=500,
                    no_cql=True,
                )


# --- fetch_github_schema raml-util rewriting ---------------------------------
from folioclient.FolioClient import RAML_UTIL_URL
from folioclient._schema_refs import dereference


def _fully_resolve(schema):
    """Assert the schema is JSON serializable and has no unresolved relative $refs.

    (Circular refs are left as absolute-URL "$ref" markers, which is allowed.)
    """
    def check(node):
        if isinstance(node, dict):
            ref = node.get("$ref")
            assert not isinstance(ref, str) or ref.startswith("http"), f"unresolved $ref: {ref}"
            for v in node.values():
                check(v)
        elif isinstance(node, list):
            for v in node:
                check(v)

    json.dumps(schema)
    check(schema)
    return schema


def _mock_get(responses):
    def _get(url, *args, **kwargs):
        resp = Mock()
        resp.text = responses[url]
        resp.raise_for_status = Mock()
        return resp

    return _get


@pytest.mark.parametrize(
    "ref",
    [
        "../raml-util/x",
        "../../raml-util/x",
        "../../../raml-util/x",
        "../../../../raml-util/x",
        "raml-util/x",
    ],
)
def test_fetch_github_schema_rewrites_raml_util(ref):
    url = "https://raw.githubusercontent.com/o/r/sha/s.json"
    body = json.dumps({"$ref": ref})
    with patch("httpx2.get", _mock_get({url: body})):
        assert FolioClient.fetch_github_schema(url) == {"$ref": f"{RAML_UTIL_URL}/x"}


def test_fetch_github_schema_is_idempotent():
    url = "https://raw.githubusercontent.com/o/r/sha/s.json"
    original = {"$ref": f"{RAML_UTIL_URL}/schemas/tags.schema", "d": "see raml-util docs"}
    body = json.dumps(original).replace("see raml-util docs", "see /raml-util docs")
    with patch("httpx2.get", _mock_get({url: body})):
        result = FolioClient.fetch_github_schema(url)
    assert result["$ref"] == original["$ref"]
    assert result["d"] == "see /raml-util docs"


def test_fetch_github_schema_dereferences_deep_raml_util_ref():
    base = "https://raw.githubusercontent.com/folio-org/acq-models/sha/mod-orders-storage/schemas/po.json"
    tags = f"{RAML_UTIL_URL}/schemas/tags.schema"
    responses = {
        base: json.dumps({"type": "object", "properties": {"tags": {"$ref": "../../../raml-util/schemas/tags.schema"}}}),
        tags: json.dumps({"type": "object", "properties": {"tagList": {"type": "array"}}}),
    }
    with patch("httpx2.get", _mock_get(responses)):
        schema = FolioClient.fetch_github_schema(base)
        result = dereference(schema, base, FolioClient.fetch_github_schema)
    assert result["properties"]["tags"]["properties"]["tagList"] == {"type": "array"}


# Network tests: acq-models is a git submodule of the acq modules, so raw.githubusercontent
# can't reach its files through the parent repo. Look up the submodule SHA that mod-orders
# currently pins, so upstream changes to how schemas are built surface as failures here.
@pytest.fixture(scope="module")
def acq_models_sha():
    resp = httpx2.get(
        "https://api.github.com/repos/folio-org/mod-orders/contents/ramls/acq-models",
        headers=FolioClient.get_github_request_headers(),
        follow_redirects=True,
    )
    resp.raise_for_status()
    info = resp.json()
    assert info["type"] == "submodule"
    return info["sha"]


@pytest.mark.integration
@pytest.mark.parametrize(
    "path",
    [
        "mod-orders/schemas/composite_purchase_order.json",
        "mod-orders-storage/schemas/purchase_order.json",
        "mod-orgs/schemas/organization.json",
    ],
)
def test_acq_models_schemas_dereference(acq_models_sha, path):
    url = f"https://raw.githubusercontent.com/folio-org/acq-models/{acq_models_sha}/{path}"
    schema = FolioClient.fetch_github_schema(url)
    result = dereference(schema, url, FolioClient.fetch_github_schema)
    assert result["properties"]
    _fully_resolve(result)


# Latest-release network tests: a SNAPSHOT module version makes get_module_version return
# None, so get_from_github resolves the latest GitHub release. Catches upstream changes to
# schema layout or ref style that break our resolution.
@pytest.mark.integration
@pytest.mark.parametrize(
    "module,method",
    [
        ("mod-inventory-storage", "get_instance_json_schema"),
        ("mod-inventory-storage", "get_holdings_schema"),
        ("mod-inventory-storage", "get_item_schema"),
        ("mod-users", "get_user_schema"),
    ],
)
@patch.object(FolioClient, "_initial_ecs_check")
def test_latest_release_schemas_dereference(mock_ecs_check, module, method):
    with folio_auth_patcher():
        fc = FolioClient("https://example.com", "tenant", "user", "pass")
        fc.__dict__["module_versions"] = [f"{module}-99.0.0-SNAPSHOT"]
        schema = getattr(fc, method)()
    assert schema["properties"]
    _fully_resolve(schema)


# --- dereference(): deterministic, document-relative $ref resolution -----------

def _loader_for(docs, base="http://example.test/schemas/"):
    fetched = []

    def loader(url):
        assert url.startswith(base), url
        fetched.append(url)
        return json.loads(json.dumps(docs[url[len(base):]]))

    return loader, fetched


def _generated_tree(n, seed):
    """n files that reference each other by identical relative strings ("f<k>.json")."""
    import random

    rnd = random.Random(seed)
    docs = {}
    for i in range(n):
        props = {}
        for j in range(rnd.randint(2, 5)):
            target = rnd.randrange(i + 1, n + 1)
            props[f"p{j}"] = {"$ref": f"f{target}.json"} if target < n else {"type": f"leaf{j}"}
        docs[f"f{i}.json"] = {"type": "object", "title": f"f{i}", "properties": props}
    docs[f"f{n}.json"] = {"type": "string", "title": f"f{n}"}
    return docs


def _expected(docs, name):
    d = docs[name]
    if "properties" not in d:
        return d
    props = {
        k: (_expected(docs, v["$ref"]) if "$ref" in v else v) for k, v in d["properties"].items()
    }
    return {**d, "properties": props}


@pytest.mark.parametrize("seed", range(10))
def test_dereference_is_deterministic_and_correct(seed):
    """Regression: jsonref 1.1.0 (proxies=False) returned content of the wrong file for
    some refs because _walk_refs memoizes by id() of objects that are freed mid-walk."""
    base = "http://example.test/schemas/"
    docs = _generated_tree(14, seed)
    loader, _ = _loader_for(docs, base)
    expected = _expected(docs, "f0.json")
    for _ in range(50):
        root = loader(base + "f0.json")
        assert dereference(root, base + "f0.json", loader) == expected


def test_dereference_fetches_each_document_once():
    base = "http://example.test/schemas/"
    docs = _generated_tree(14, 3)
    loader, fetched = _loader_for(docs, base)
    dereference(loader(base + "f0.json"), base + "f0.json", loader)
    assert len(fetched) == len(set(fetched))


def test_dereference_resolves_relative_refs_against_containing_document():
    base = "http://example.test/schemas/"
    docs = {
        "a/b/root.json": {"properties": {"x": {"$ref": "../common/mid.json"}}},
        # "./leaf.json" must resolve against a/common/, not against a/b/
        "a/common/mid.json": {"title": "mid", "properties": {"y": {"$ref": "./leaf.json"}}},
        "a/common/leaf.json": {"title": "leaf", "type": "array"},
        "a/b/leaf.json": {"title": "WRONG", "type": "string"},
    }
    loader, _ = _loader_for(docs, base)
    url = base + "a/b/root.json"
    result = dereference(loader(url), url, loader)
    assert result["properties"]["x"]["properties"]["y"] == {"title": "leaf", "type": "array"}


def test_dereference_fragments_and_sibling_merge():
    base = "http://example.test/schemas/"
    docs = {
        "root.json": {
            "properties": {
                "a": {"$ref": "defs.json#/definitions/a~1b", "description": "override"},
                "b": {"$ref": "#/definitions/local"},
            },
            "definitions": {"local": {"type": "integer"}},
        },
        "defs.json": {"definitions": {"a/b": {"type": "string", "description": "orig"}}},
    }
    loader, _ = _loader_for(docs, base)
    result = dereference(loader(base + "root.json"), base + "root.json", loader)
    assert result["properties"]["a"] == {"type": "string", "description": "override"}
    assert result["properties"]["b"] == {"type": "integer"}


def test_dereference_cycle_leaves_absolute_marker():
    base = "http://example.test/schemas/"
    docs = {
        "node.json": {"type": "object", "properties": {"child": {"$ref": "node.json"}, "id": {"type": "string"}}},
        "a.json": {"properties": {"b": {"$ref": "b.json"}}},
        "b.json": {"properties": {"a": {"$ref": "a.json"}}},
    }
    loader, _ = _loader_for(docs, base)
    node = dereference(loader(base + "node.json"), base + "node.json", loader)
    assert node["properties"]["child"] == {"$ref": base + "node.json"}
    assert node["properties"]["id"] == {"type": "string"}
    a = dereference(loader(base + "a.json"), base + "a.json", loader)
    assert a["properties"]["b"]["properties"]["a"] == {"$ref": base + "a.json"}
    json.dumps(node), json.dumps(a)


def test_dereference_returns_independent_copies():
    base = "http://example.test/schemas/"
    docs = {
        "root.json": {"properties": {"p": {"$ref": "t.json"}, "q": {"$ref": "t.json"}}},
        "t.json": {"type": "string"},
    }
    loader, _ = _loader_for(docs, base)
    result = dereference(loader(base + "root.json"), base + "root.json", loader)
    result["properties"]["p"]["type"] = "changed"
    assert result["properties"]["q"] == {"type": "string"}


@pytest.mark.integration
def test_composite_purchase_order_reference_numbers_is_stable():
    sha = "afd8640ce5a1b0333126fba1f9d08d24150023e3"
    url = (
        "https://raw.githubusercontent.com/folio-org/acq-models/"
        f"{sha}/mod-orders/schemas/composite_purchase_order.json"
    )
    loader = FolioClient.fetch_github_schema
    for _ in range(20):
        result = dereference(loader(url), url, loader)
        ref_numbers = result["properties"]["poLines"]["items"]["properties"]["vendorDetail"][
            "properties"
        ]["referenceNumbers"]
        assert ref_numbers["type"] == "array"
        assert ref_numbers["items"]["description"] == "Reference number item"


def test_construct_timeout_accepts_httpx2_float_and_dict():
    t = httpx2.Timeout(3.0)
    assert FolioClient._construct_timeout(t) is t
    assert FolioClient._construct_timeout(5).connect == 5
    assert FolioClient._construct_timeout({"connect": 2.0}).connect == 2.0


def test_construct_timeout_rejects_legacy_httpx_timeout():
    """A Timeout from the old httpx package gets a clear error, not a late httpx2 TypeError."""
    legacy_cls = type("Timeout", (), {"__module__": "httpx._config"})
    legacy_timeout = legacy_cls()
    with pytest.raises(TypeError, match="httpx2.Timeout"):
        FolioClient._construct_timeout(legacy_timeout)


@pytest.mark.parametrize("verify", [True, False, "ctx"])
@patch.object(FolioClient, "_initial_ecs_check")
def test_ssl_verify_forwarded_to_http_clients(mock_ecs_check, verify):
    import ssl

    verify_value = ssl.create_default_context() if verify == "ctx" else verify
    with folio_auth_patcher() as mock_folio_auth:
        mock_folio_auth.return_value = Mock()
        fc = FolioClient("https://example.com", "tenant", "user", "pass", ssl_verify=verify_value)
        with patch("folioclient.FolioClient.httpx2.Client") as sync_cls:
            fc.get_folio_http_client()
            assert sync_cls.call_args.kwargs["verify"] is verify_value
        with patch("folioclient.FolioClient.httpx2.AsyncClient") as async_cls:
            fc.get_folio_http_client_async()
            assert async_cls.call_args.kwargs["verify"] is verify_value
