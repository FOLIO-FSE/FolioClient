"""
Integration tests for FolioClient against FOLIO community snapshot environment.

These tests are designed to run against the live FOLIO snapshot system and are
disabled by default to prevent them from running during normal test execution.

To run these tests:
    pytest tests/integration_tests.py --run-integration

Environment: FOLIO Community Snapshot
- URL: https://folio-etesting-snapshot-kong.ci.folio.org (Eureka)
- Tenant: diku
- Username: diku_admin
- Password: admin
"""

import pytest
import asyncio
import httpx2
import os
from uuid import uuid4

from folioclient import FolioClient, RetryPolicy
from folioclient.exceptions import (
    FolioAuthenticationError,
    FolioPermissionError,
    FolioResourceNotFoundError,
    FolioClientClosed,
    FolioBadGatewayError,
    FolioServiceUnavailableError,
)


# Test configuration
# pragma: warning disable=SC2068

# Base tenant/credentials for the snapshot Eureka environments (gateway_url is supplied
# by the per-environment configs below; the Okapi snapshot environments are decommissioned)
SNAPSHOT_CONFIG = {
    "tenant_id": "diku",
    "username": os.environ.get("FOLIO_SNAPSHOT_USERNAME", "diku_admin"),
    "password": os.environ.get("FOLIO_SNAPSHOT_PASSWORD", "admin"),
}

# pragma: warning disable=SC2068
SNAPSHOT_EUREKA_CONFIG = {
    "gateway_url": "https://folio-etesting-snapshot-kong.ci.folio.org"
}

# # pragma: warning disable=SC2068
# SNAPSHOT_2_EUREKA_CONFIG = {
#     "gateway_url": "https://folio-etesting-snapshot2-kong.ci.folio.org"
# }

# pragma: warning disable=SC2068
SNAPSHOT_EUREKA_ECS_CONFIG = {
    "gateway_url": "https://ecs-folio-etesting-snapshot-kong.ci.folio.org",
    "tenant_id": "consortium",
    "username": os.environ.get("FOLIO_ECS_EUREKA_USERNAME", "consortium_admin"),
    "password": os.environ.get("FOLIO_ECS_EUREKA_PASSWORD", "admin"),
}

# pragma: warning disable=SC2068
BUGFEST_CONFIG = {
    "gateway_url": "https://kong-bugfest-sunflower.int.aws.folio.org",
    "tenant_id": "fs09000000",
    "username": os.environ.get("FOLIO_BUGFEST_USERNAME", "folio"),
    "password": os.environ.get("FOLIO_BUGFEST_PASSWORD", "folio"),
}

BUGFEST_NEXT_CONFIG = {
    "gateway_url": "https://kong-bugfest-trillium.int.aws.folio.org",
}

# Pytest markers
pytestmark = pytest.mark.integration


SERVER_CONFIGS = [
    ("eureka", {**SNAPSHOT_CONFIG, **SNAPSHOT_EUREKA_CONFIG}),
    ("eureka-ecs", SNAPSHOT_EUREKA_ECS_CONFIG),
    # ("snapshot-2-eureka", {**SNAPSHOT_CONFIG, **SNAPSHOT_2_EUREKA_CONFIG}),
    ("bugfest", BUGFEST_CONFIG),
    ("bugfest-next", {**BUGFEST_CONFIG, **BUGFEST_NEXT_CONFIG}),
]


@pytest.fixture(params=[name for name, _ in SERVER_CONFIGS], ids=[name for name, _ in SERVER_CONFIGS])
def server_config(request):
    """
    Parametrized fixture that yields one server config dict per test invocation.

    Use environment variable INTEGRATION_SERVER to limit to a single config name,
    e.g. INTEGRATION_SERVER=eureka pytest tests/integration_tests.py --run-integration
    """
    desired = request.config.getoption("--integration-server") or os.environ.get("INTEGRATION_SERVER")
    name = request.param
    if desired and name != desired:
        pytest.skip(f"Skipping config '{name}' (only running '{desired}')")
    # Default: parametrize over all configs
    name = request.param
    for n, cfg in SERVER_CONFIGS:
        if n == name:
            return cfg
    pytest.skip("No matching server config found")


@pytest.fixture
def folio_client(server_config):
    """Create a FolioClient instance for testing using the current server_config."""
    try:
        return FolioClient(**server_config)
    except httpx2.ConnectError as e:
        pytest.fail(f"Failed to create FolioClient for {server_config.get('gateway_url')}: {e}")


@pytest.fixture
async def async_folio_client(server_config):
    """Create an async FolioClient instance for testing using the current server_config."""
    try:
        async with FolioClient(**server_config) as client:
            yield client
    except httpx2.ConnectError as e:
        pytest.fail(f"Failed to create async FolioClient for {server_config.get('gateway_url')}: {e}")


@pytest.fixture
def folio_client_ecs(server_config):
    """Create a FolioClient instance for ECS testing; skip if config is not ECS."""
    if server_config.get("tenant_id") != "consortium":
        pytest.skip("Server config is not an ECS config")
    try:
        return FolioClient(**server_config)
    except (httpx2.ConnectError, httpx2.HTTPStatusError) as e:
        pytest.fail(
            "Failed to create FolioClient for ECS tests due to connection error: "
            f"{e.response.text or e}")

class TestBasicFunctionality:
    """Test basic FolioClient functionality."""

    def test_client_initialization(self, server_config):
        """Test that FolioClient initializes correctly."""
        client = FolioClient(**server_config)
        assert client.gateway_url == server_config["gateway_url"]
        assert client.tenant_id == server_config["tenant_id"]
        assert not client.is_closed

    def test_context_manager_sync(self, server_config):
        """Test synchronous context manager functionality."""
        with FolioClient(**server_config) as client:
            assert not client.is_closed
            # Test basic authentication by checking if we can get current user
            current_user = client.current_user
            assert current_user is not None

        assert client.is_closed

    async def test_context_manager_async(self, server_config):
        """Test asynchronous context manager functionality."""
        async with FolioClient(**server_config) as client:
            assert not client.is_closed
            # Test basic authentication by checking if we can get current user
            current_user = client.current_user
            assert current_user is not None

        assert client.is_closed

    def test_authentication_properties(self, folio_client):
        """Test authentication-related properties."""
        with folio_client:
            # Test that authentication properties are accessible
            assert folio_client.current_user is not None
            assert folio_client.access_token is not None
            assert len(folio_client.access_token) > 0

    def test_invalid_credentials(self, server_config):
        """Test behavior with invalid credentials."""
        invalid_config = server_config.copy()
        invalid_config["password"] = "invalid_password"

        with pytest.raises((FolioAuthenticationError, Exception)):
            with FolioClient(**invalid_config) as client:
                client.current_user


class TestUserManagement:
    """Test user-related functionality."""

    def test_get_users(self, folio_client):
        """Test fetching users."""
        with folio_client:
            users = folio_client.folio_get("/users", query_params={"limit": 10})
            assert "users" in users
            assert isinstance(users["users"], list)
            assert users["totalRecords"] >= 0

    def test_get_user_by_id(self, folio_client):
        """Test fetching a specific user by ID."""
        with folio_client:
            # Get current user ID
            current_user_id = folio_client.current_user

            # Fetch user by ID
            user = folio_client.folio_get(f"/users/{current_user_id}")
            assert user["id"] == current_user_id
            assert "username" in user

    def test_get_nonexistent_user(self, folio_client):
        """Test fetching a non-existent user."""
        with folio_client:
            fake_uuid = "00000000-0000-0000-0000-000000000000"
            with pytest.raises(FolioResourceNotFoundError):
                folio_client.folio_get(f"/users/{fake_uuid}")

    async def test_get_users_async(self, async_folio_client):
        """Test async user fetching."""
        users = await async_folio_client.folio_get_async("/users", query_params={"limit": 5})
        assert "users" in users
        assert isinstance(users["users"], list)

    def test_user_post_put_get_delete_lifecycle(self, folio_client):
        """Test user create/update/get/delete lifecycle across environments."""
        with folio_client:
            user_id = str(uuid4())
            initial_barcode = user_id
            updated_barcode = str(uuid4())
            username = f"integration_{user_id[:12]}"
            created = False

            try:
                current_user = folio_client.folio_get(f"/users/{folio_client.current_user}")
            except FolioPermissionError:
                pytest.skip("Insufficient permissions to read current user for lifecycle test")

            patron_group = current_user.get("patronGroup")
            if not patron_group:
                pytest.skip("Current user has no patronGroup; cannot create lifecycle test user")

            personal_payload = {
                "lastName": "IntegrationLifecycle",
                "firstName": "Test",
            }
            if current_user.get("personal", {}).get("preferredContactTypeId"):
                personal_payload["preferredContactTypeId"] = current_user["personal"][
                    "preferredContactTypeId"
                ]

            create_payload = {
                "id": user_id,
                "username": username,
                "active": True,
                "patronGroup": patron_group,
                "type": current_user.get("type", "patron"),
                "barcode": initial_barcode,
                "personal": personal_payload,
            }

            try:
                folio_client.folio_post("/users", create_payload)
                created = True

                created_user = folio_client.folio_get(f"/users/{user_id}")
                assert created_user["id"] == user_id
                assert created_user.get("barcode") == initial_barcode

                created_user["barcode"] = updated_barcode
                folio_client.folio_put(f"/users/{user_id}", created_user)

                updated_user = folio_client.folio_get(f"/users/{user_id}")
                assert updated_user["id"] == user_id
                assert updated_user.get("barcode") == updated_barcode
            except FolioPermissionError:
                pytest.skip("Insufficient permissions to create/update users for lifecycle test")
            finally:
                if created:
                    folio_client.folio_delete(f"/users/{user_id}")

                with pytest.raises(FolioResourceNotFoundError):
                    folio_client.folio_get(f"/users/{user_id}")


class TestInventoryManagement:
    """Test inventory-related functionality."""

    def test_get_instances(self, folio_client):
        """Test fetching inventory instances."""
        with folio_client:
            instances = folio_client.folio_get("/instance-storage/instances", query_params={"limit": 10})
            assert "instances" in instances
            assert isinstance(instances["instances"], list)
            assert instances["totalRecords"] >= 0

    def test_get_holdings(self, folio_client):
        """Test fetching holdings records."""
        with folio_client:
            holdings = folio_client.folio_get("/holdings-storage/holdings", query_params={"limit": 10})
            assert "holdingsRecords" in holdings
            assert isinstance(holdings["holdingsRecords"], list)

    def test_get_items(self, folio_client):
        """Test fetching item records."""
        with folio_client:
            items = folio_client.folio_get("/item-storage/items", query_params={"limit": 10})
            assert "items" in items
            assert isinstance(items["items"], list)

    def test_search_instances_by_query(self, folio_client):
        """Test searching instances with CQL query."""
        with folio_client:
            # Search for instances with a common title pattern
            query = 'title="*"'
            instances = folio_client.folio_get("/search/instances", query=query, query_params={"limit": 5})
            assert "instances" in instances
            assert isinstance(instances["instances"], list)


class TestCirculationManagement:
    """Test circulation-related functionality."""

    def test_get_loans(self, folio_client):
        """Test fetching loan records."""
        with folio_client:
            loans = folio_client.folio_get("/loan-storage/loans", query_params={"limit": 10})
            assert "loans" in loans
            assert isinstance(loans["loans"], list)

    def test_get_requests(self, folio_client):
        """Test fetching request records."""
        with folio_client:
            requests = folio_client.folio_get("/request-storage/requests", query_params={"limit": 10})
            assert "requests" in requests
            assert isinstance(requests["requests"], list)

    def test_get_loan_policies(self, folio_client):
        """Test fetching loan policies."""
        with folio_client:
            policies = folio_client.folio_get("/loan-policy-storage/loan-policies", query_params={"limit": 10})
            assert "loanPolicies" in policies
            assert isinstance(policies["loanPolicies"], list)


class TestDataPagination:
    """Test pagination functionality."""

    def test_folio_get_all_users(self, folio_client):
        """Test getting all users with pagination."""
        with folio_client:
            all_users = []
            for user in folio_client.folio_get_all("/users", "users"):
                all_users.append(user)
                # Limit to first few users for testing
                if len(all_users) >= 10:
                    break

            assert len(all_users) > 0
            assert all(isinstance(user, dict) for user in all_users)

    def test_folio_get_all_with_query(self, folio_client):
        """Test pagination with query parameters."""
        with folio_client:
            query = "active==true"
            active_users = []
            for user in folio_client.folio_get_all("/users", "users", query=query):
                active_users.append(user)
                # Limit for testing
                if len(active_users) >= 5:
                    break

            assert len(active_users) > 0
            # Verify all returned users are active
            for user in active_users:
                assert user.get("active", False) is True


class TestErrorHandling:
    """Test error handling and exception mapping."""

    def test_permission_error(self, folio_client):
        """Test that permission errors are properly handled."""
        with folio_client:
            # Try to access an endpoint that might require higher permissions
            # Using a relatively safe endpoint that might have restrictions
            try:
                # Try to access administrative configurations
                folio_client.folio_get("/configurations/entries")
                # If this succeeds, the user has the necessary permissions
                # which is fine for this test
            except FolioPermissionError:
                # This is what we expect if permissions are restricted
                pytest.skip("User has restricted permissions (expected)")
            except FolioResourceNotFoundError:
                # The endpoint might not exist in this FOLIO version
                pytest.skip("Configurations endpoint not available")
            except Exception:
                # Other errors are acceptable for this test
                # We mainly want to ensure the client doesn't crash
                pass

    def test_not_found_error(self, folio_client):
        """Test 404 error handling."""
        with folio_client:
            with pytest.raises(FolioResourceNotFoundError):
                folio_client.folio_get("/definitely-nonexistent-endpoint-12345")

    def test_network_error_handling(self):
        """Test network error handling with invalid URL."""
        invalid_config = SNAPSHOT_CONFIG.copy()
        invalid_config["gateway_url"] = "https://invalid-url-that-should-not-exist.com"

        # Should raise a connection-related FOLIO exception
        with pytest.raises(Exception):  # Could be various connection errors
            with FolioClient(**invalid_config) as client:
                client.current_user


class TestCachedProperties:
    """Test cached property functionality."""

    def test_cached_properties_consistency(self, folio_client):
        """Test that cached properties return consistent values."""
        with folio_client:
            # Test current_user caching
            user1 = folio_client.current_user
            user2 = folio_client.current_user
            assert user1 == user2

            # Test identifier_types caching
            types1 = folio_client.identifier_types
            types2 = folio_client.identifier_types
            assert types1 == types2
            assert isinstance(types1, list)

    def test_service_points_cached_property(self, folio_client):
        """Test service_points cached property consistency."""
        with folio_client:
            try:
                service_points_1 = folio_client.service_points
                service_points_2 = folio_client.service_points
            except FolioPermissionError:
                pytest.skip("Insufficient permissions to read service points")
            except FolioResourceNotFoundError:
                pytest.skip("Service points endpoint not available in this environment")

            assert isinstance(service_points_1, list)
            assert service_points_1 == service_points_2
            assert service_points_1 is service_points_2

    def test_clear_cached_properties(self, folio_client):
        """Test clearing cached properties."""
        with folio_client:
            # Access a cached property
            original_types = folio_client.identifier_types

            # Clear cached properties
            folio_client._clear_cached_properties()

            # Access again - should work (might be same value but freshly fetched)
            new_types = folio_client.identifier_types
            assert isinstance(new_types, list)


class TestAsyncFunctionality:
    """Test asynchronous functionality."""

    async def test_async_basic_operations(self, async_folio_client):
        """Test basic async operations."""
        # Test async user fetching
        users = await async_folio_client.folio_get_async("/users", query_params={"limit": 5})
        assert "users" in users

        # Test async instance fetching
        instances = await async_folio_client.folio_get_async("/instance-storage/instances", query_params={"limit": 5})
        assert "instances" in instances

    async def test_async_error_handling(self, async_folio_client):
        """Test async error handling."""
        with pytest.raises(FolioResourceNotFoundError):
            await async_folio_client.folio_get_async("/definitely-nonexistent-endpoint-12345")


@pytest.mark.ecs
class TestECSFunctionality:
    """Test ECS (External Catalog Service) functionality - DISABLED for snapshot."""

    def test_is_ecs_property(self, folio_client):
        """Test is_ecs property."""
        with folio_client:
            # This would test ECS detection if available
            is_ecs = folio_client.is_ecs
            assert isinstance(is_ecs, bool)

    def test_is_ecs_property_ecs_client(self, folio_client_ecs):
        """Test is_ecs property with ECS-configured client."""
        with folio_client_ecs:
            is_ecs = folio_client_ecs.is_ecs
            assert is_ecs is True

    def test_ecs_central_tenant_id_property(self, folio_client_ecs):
        """Test ecs_central_tenant_id property."""
        with folio_client_ecs:
            # This would test ECS central tenant ID if available
            central_tenant_id = folio_client_ecs.ecs_central_tenant_id
            if central_tenant_id is not None:
                assert isinstance(central_tenant_id, str)
                assert len(central_tenant_id) > 0

    def test_ecs_consortium_property(self, folio_client_ecs):
        """Test ecs_consortium property."""
        with folio_client_ecs:
            # This would test ECS consortium object if available
            consortium = folio_client_ecs.ecs_consortium
            if consortium is not None:
                assert isinstance(consortium, dict)
                assert "id" in consortium

    def test_ecs_members_property(self, folio_client):
        """Test ecs_members property."""
        with folio_client:
            # This would test ECS member tenants if available
            members = folio_client.ecs_members
            assert isinstance(members, list)
            if members:
                for member in members:
                    assert isinstance(member, dict)
                    assert "id" in member

    def test_context_manager_logout_after_tenant_switch(self, folio_client_ecs):
        """Verify __exit__ logs out cleanly after switching to a member tenant."""
        members = folio_client_ecs.ecs_members
        if not members:
            pytest.skip("No ECS member tenants available for logout test")

        member_tenant = members[0]["id"]

        with folio_client_ecs as client:
            client.tenant_id = member_tenant
            assert client.tenant_id == member_tenant

        assert client.is_closed is True
        with pytest.raises(FolioClientClosed):
            _ = client.cookies

    @pytest.mark.skip(reason="ECS functionality not available in snapshot environment")
    def test_ecs_central_tenant_id_setter(self, folio_client):
        """Test setting ecs_central_tenant_id."""
        with folio_client:
            # This would test setting ECS central tenant if available
            original_central_tenant = folio_client.ecs_central_tenant_id

            # In a real ECS environment, you would test:
            # folio_client.ecs_central_tenant_id = "some_central_tenant_id"
            # assert folio_client.ecs_central_tenant_id == "some_central_tenant_id"

            # For now, just ensure the property is accessible
            assert original_central_tenant is None or isinstance(original_central_tenant, str)

    @pytest.mark.skip(reason="ECS functionality not available in snapshot environment")
    def test_tenant_switching_in_ecs(self, folio_client):
        """Test tenant switching functionality in ECS environment."""
        with folio_client:
            # This would test tenant switching if ECS is available
            original_tenant = folio_client.tenant_id

            # In a real ECS environment, you would test:
            # if folio_client.is_ecs and folio_client.ecs_members:
            #     member_tenant = folio_client.ecs_members[0]["id"]
            #     folio_client.tenant_id = member_tenant
            #     assert folio_client.tenant_id == member_tenant
            #     folio_client.tenant_id = original_tenant

            # For now, just ensure the tenant_id property works
            assert isinstance(original_tenant, str)
            assert len(original_tenant) > 0


class FaultInjector:
    """Fail the first N matching requests, then let traffic through to the real server.

    FOLIO can't be made to emit 502s on demand, so this wraps the real network transport
    of every httpx2 client created while it is active (including the bare client FolioAuth
    uses for login). Matching requests are answered with a synthetic failure *instead of*
    being sent; everything else, and every request after the budget is spent, is real.
    """

    def __init__(self, fault, times, path_contains, skip=0):
        self.fault = fault  # callable(request) -> httpx2.Response, or an Exception
        self.remaining = times
        self.skip = skip  # matching requests to let through before injecting
        self.injected = 0
        self.path_contains = path_contains

    def _next(self, request):
        if self.remaining > 0 and self.path_contains in request.url.path:
            if self.skip > 0:
                self.skip -= 1
                return None
            self.remaining -= 1
            self.injected += 1
            fault = self.fault
            if isinstance(fault, Exception) or (isinstance(fault, type) and issubclass(fault, Exception)):
                raise fault("injected fault", request=request) if isinstance(fault, type) else fault
            return fault(request)
        return None

    def wrap(self, client):
        injector = self

        sync_inner = client._transport.handle_request

        def handle_request(request):
            return injector._next(request) or sync_inner(request)

        client._transport.handle_request = handle_request
        return client

    def wrap_async(self, client):
        injector = self

        async_inner = client._transport.handle_async_request

        async def handle_async_request(request):
            return injector._next(request) or await async_inner(request)

        client._transport.handle_async_request = handle_async_request
        return client


def _status(code, **headers):
    return lambda request: httpx2.Response(code, request=request, headers=headers, json={})


@pytest.fixture
def inject(monkeypatch):
    """Return a function that activates a FaultInjector for all httpx2 clients created after."""
    real_client, real_async = httpx2.Client, httpx2.AsyncClient

    def activate(fault, times=1, path_contains="/users", skip=0):
        injector = FaultInjector(fault, times, path_contains, skip)

        class FaultyClient(real_client):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                injector.wrap(self)

        class FaultyAsyncClient(real_async):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                injector.wrap_async(self)

        monkeypatch.setattr(httpx2, "Client", FaultyClient)
        monkeypatch.setattr(httpx2, "AsyncClient", FaultyAsyncClient)
        return injector

    return activate


FAST_RETRY = RetryPolicy(max_retries=3, initial_delay=0.05, factor=2)
USERS = {"query_params": {"limit": 1}}


class TestRetryHandlers:
    """Exercise retry/recovery against a live server by injecting transient faults.

    The injected failures are synthetic, but login, token handling, request construction
    and the eventual successful response are all real.
    """

    def _client(self, server_config, policy=FAST_RETRY):
        return FolioClient(**server_config, retry_policy=policy)

    @pytest.mark.parametrize("code", [502, 503, 504])
    def test_get_retries_gateway_errors(self, server_config, inject, code):
        client = self._client(server_config)
        injector = inject(_status(code), times=2)
        with client:
            users = client.folio_get("/users", "users", **USERS)
        assert injector.injected == 2
        assert len(users) == 1

    def test_get_retries_connect_error(self, server_config, inject):
        client = self._client(server_config)
        injector = inject(httpx2.ConnectError, times=1)
        with client:
            assert client.folio_get("/users", "users", **USERS)
        assert injector.injected == 1

    def test_get_retries_timeout(self, server_config, inject):
        client = self._client(server_config)
        injector = inject(httpx2.ReadTimeout, times=1)
        with client:
            assert client.folio_get("/users", "users", **USERS)
        assert injector.injected == 1

    def test_get_honors_retry_after(self, server_config, inject):
        client = self._client(server_config, RetryPolicy(max_retries=1, initial_delay=0.01))
        injector = inject(_status(429, **{"Retry-After": "1"}), times=1)
        import time

        start = time.monotonic()
        with client:
            assert client.folio_get("/users", "users", **USERS)
        assert time.monotonic() - start >= 1
        assert injector.injected == 1

    def test_get_rides_out_503_with_retry_after_when_retries_are_off(self, server_config, inject):
        """A server-directed retry needs no max_retries, only the default policy."""
        client = self._client(server_config, RetryPolicy(initial_delay=0.01))
        injector = inject(_status(503, **{"Retry-After": "1"}), times=2)
        import time

        start = time.monotonic()
        with client:
            assert client.folio_get("/users", "users", **USERS)
        assert time.monotonic() - start >= 2
        assert injector.injected == 2

    def test_503_without_retry_after_is_not_retried_when_retries_are_off(
        self, server_config, inject
    ):
        client = self._client(server_config, RetryPolicy(initial_delay=0.01))
        injector = inject(_status(503), times=2)
        with client:
            with pytest.raises(FolioServiceUnavailableError):
                client.folio_get("/users", "users", **USERS)
        assert injector.injected == 1

    def test_get_gives_up_after_max_retries(self, server_config, inject):
        client = self._client(server_config, RetryPolicy(max_retries=2, initial_delay=0.01))
        injector = inject(_status(502), times=10)
        with client:
            with pytest.raises(FolioBadGatewayError):
                client.folio_get("/users", "users", **USERS)
        assert injector.injected == 3

    def test_get_without_policy_does_not_retry(self, server_config, inject):
        client = self._client(server_config, RetryPolicy())
        injector = inject(_status(502), times=1)
        with client:
            with pytest.raises(FolioBadGatewayError):
                client.folio_get("/users", "users", **USERS)
        assert injector.injected == 1

    @pytest.mark.asyncio
    async def test_async_get_retries_gateway_errors(self, server_config, inject):
        client = self._client(server_config)
        injector = inject(_status(503), times=2)
        async with client:
            users = await client.folio_get_async("/users", "users", **USERS)
        assert injector.injected == 2
        assert len(users) == 1

    def test_login_retries_gateway_errors(self, server_config, inject):
        injector = inject(_status(503), times=1, path_contains="/authn/login")
        client = self._client(server_config)  # constructor logs in
        assert injector.injected == 1
        with client:
            assert client.folio_get("/users", "users", **USERS)

    def test_remote_protocol_error_rebuilds_client(self, server_config, inject):
        client = self._client(server_config, RetryPolicy())  # works with no retry policy
        injector = inject(httpx2.RemoteProtocolError, times=1)
        with client:
            first = client.httpx_client
            assert client.folio_get("/users", "users", **USERS)
            assert client.httpx_client is not first
        assert injector.injected == 1

    @pytest.mark.asyncio
    async def test_async_remote_protocol_error_rebuilds_client(self, server_config, inject):
        client = self._client(server_config, RetryPolicy())
        injector = inject(httpx2.RemoteProtocolError, times=1)
        async with client:
            first = client.async_httpx_client
            assert await client.folio_get_async("/users", "users", **USERS)
            assert client.async_httpx_client is not first
        assert injector.injected == 1

    def test_unexpected_403_is_replayed_once(self, server_config, inject, monkeypatch):
        monkeypatch.setenv("FOLIOCLIENT_FORBIDDEN_RETRY_DELAY", "0")
        client = self._client(server_config, RetryPolicy())
        injector = inject(_status(403), times=1)
        with client:
            assert client.folio_get("/users", "users", **USERS)
        assert injector.injected == 1

    def test_unexpected_401_refreshes_token_and_replays(self, server_config, inject):
        client = self._client(server_config, RetryPolicy())
        injector = inject(_status(401), times=1)
        with client:
            assert client.folio_get("/users", "users", **USERS)
        assert injector.injected == 1

    # --- folio_get_all: each page goes through folio_get, so each is retried on its own ---

    @staticmethod
    def _ids(items):
        return sorted(i["id"] for i in items)

    @pytest.mark.parametrize("query", ["cql.allRecords=1", None], ids=["offset", "id-offset"])
    def test_get_all_retries_a_failed_page(self, server_config, inject, query):
        from itertools import islice

        with FolioClient(**server_config) as baseline:
            expected = list(islice(baseline.folio_get_all("/users", "users", query, limit=1), 3))
        if len(expected) < 3:
            pytest.skip("needs at least 3 users to paginate")

        client = self._client(server_config)
        injector = inject(_status(502), times=2, skip=1)  # page 1 succeeds, page 2 fails twice
        with client:
            got = list(islice(client.folio_get_all("/users", "users", query, limit=1), 3))
        assert injector.injected == 2
        assert len(got) == 3
        assert len({i["id"] for i in got}) == 3  # no duplicates from the retried page
        if query is None:  # id-offset paging is deterministic
            assert self._ids(got) == self._ids(expected)

    def test_get_all_without_policy_fails_on_transient_page(self, server_config, inject):
        client = self._client(server_config, RetryPolicy())
        injector = inject(_status(502), times=1, skip=1)
        with client:
            with pytest.raises(FolioBadGatewayError):
                list(client.folio_get_all("/users", "users", None, limit=1))
        assert injector.injected == 1

    @pytest.mark.asyncio
    @pytest.mark.parametrize("query", ["cql.allRecords=1", None], ids=["offset", "id-offset"])
    async def test_get_all_async_retries_a_failed_page(self, server_config, inject, query):
        client = self._client(server_config)
        injector = inject(_status(503), times=2, skip=1)
        got = []
        async with client:
            async for item in client.folio_get_all_async("/users", "users", query, limit=1):
                got.append(item)
                if len(got) == 3:
                    break
        if len(got) < 3:
            pytest.skip("needs at least 3 users to paginate")
        assert injector.injected == 2
        assert len({i["id"] for i in got}) == 3


class RecordSet:
    """Reference data plus a minimal instance/holdings/item created for one test."""

    def __init__(self, server_config):
        self.server_config = server_config
        self.tag = f"folioclient-it-{uuid4().hex[:8]}"
        self.created = []  # (path, id) in creation order; deleted in reverse
        self.client = None

    def create(self, path, body):
        """POST a record with a plain, no-retry client and register it for cleanup."""
        body = {"id": str(uuid4()), **body}
        self.client.folio_post(path, body)
        self.track(path, body["id"])
        return body["id"]

    def track(self, path, record_id):
        self.created.append((path, record_id))

    def forget(self, path, record_id):
        """Stop tracking a record the test deleted itself."""
        self.created.remove((path, record_id))

    def fetch(self, path, key=None, **params):
        """GET with a fresh plain client, so assertions never go through the client under test."""
        with FolioClient(**self.server_config) as reader:
            return reader.folio_get(path, key, query_params=params or None)

    def count_named(self, path, key, name):
        return len(self.fetch(path, key, query=f'name=="{name}"', limit=10))

    def cleanup(self):
        """Delete everything created, newest first. Try every record even if one fails."""
        failures = []
        for path, record_id in reversed(self.created):
            try:
                self.client.folio_delete(f"{path}/{record_id}")
            except FolioResourceNotFoundError:
                pass  # the test already removed it
            except Exception as e:  # keep going so one failure does not leak the rest
                failures.append(f"{path}/{record_id}: {type(e).__name__}: {e}")
        if failures:
            pytest.fail("Could not clean up test records:\n" + "\n".join(failures))


@pytest.fixture
def record_set(server_config):
    """Create reference data and a minimal instance, holdings record and item; always clean up.

    Skips if the account may not write inventory. Uses an existing location, since creating
    one needs a whole institution/campus/library/service point chain.
    """
    rs = RecordSet(server_config)
    with FolioClient(**server_config) as client:
        rs.client = client
        try:
            locations = client.folio_get("/locations", "locations", query_params={"limit": 1})
            if not locations:
                pytest.skip("No existing location to attach holdings to")
            instance_type = rs.create(
                "/instance-types", {"name": rs.tag, "code": rs.tag[-8:], "source": "local"}
            )
            holdings_source = rs.create("/holdings-sources", {"name": rs.tag, "source": "local"})
            material_type = rs.create("/material-types", {"name": rs.tag, "source": "local"})
            loan_type = rs.create("/loan-types", {"name": rs.tag})
            rs.instance_id = rs.create(
                "/instance-storage/instances",
                {"source": "FOLIO", "title": rs.tag, "instanceTypeId": instance_type},
            )
            rs.holdings_id = rs.create(
                "/holdings-storage/holdings",
                {
                    "instanceId": rs.instance_id,
                    "permanentLocationId": locations[0]["id"],
                    "sourceId": holdings_source,
                },
            )
            rs.item_id = rs.create(
                "/item-storage/items",
                {
                    "holdingsRecordId": rs.holdings_id,
                    "materialTypeId": material_type,
                    "permanentLoanTypeId": loan_type,
                    "status": {"name": "Available"},
                },
            )
            yield rs
        except FolioPermissionError:
            pytest.skip("Account may not create inventory records on this server")
        finally:
            rs.cleanup()


class TestWriteRetries:
    """Opt-in retries (idempotent=True) for writes, against real inventory records.

    Each test gets a real reference-data/instance/holdings/item set (see ``record_set``) and
    then fails a write transiently via the fault injector. The injected failure replaces the
    request, so FOLIO never sees it: a retried write must land exactly once.
    """

    def _client(self, server_config):
        return FolioClient(**server_config, retry_policy=FAST_RETRY)

    def test_record_set_is_consistent(self, record_set):
        item = record_set.fetch(f"/item-storage/items/{record_set.item_id}")
        assert item["holdingsRecordId"] == record_set.holdings_id
        holdings = record_set.fetch(f"/holdings-storage/holdings/{record_set.holdings_id}")
        assert holdings["instanceId"] == record_set.instance_id

    def test_idempotent_post_is_retried_and_creates_one_record(
        self, server_config, record_set, inject
    ):
        name = f"{record_set.tag}-post"
        new_id = str(uuid4())
        client = self._client(server_config)
        injector = inject(_status(502), times=2, path_contains="/loan-types")
        with client:
            client.folio_post("/loan-types", {"id": new_id, "name": name}, idempotent=True)
        record_set.track("/loan-types", new_id)
        assert injector.injected == 2
        assert record_set.count_named("/loan-types", "loantypes", name) == 1

    def test_post_without_idempotent_is_not_retried(self, server_config, record_set, inject):
        name = f"{record_set.tag}-nopost"
        client = self._client(server_config)
        injector = inject(_status(502), times=1, path_contains="/loan-types")
        with client:
            with pytest.raises(FolioBadGatewayError):
                client.folio_post("/loan-types", {"id": str(uuid4()), "name": name})
        assert injector.injected == 1
        assert record_set.count_named("/loan-types", "loantypes", name) == 0

    def test_idempotent_put_updates_the_instance(self, server_config, record_set, inject):
        path = f"/instance-storage/instances/{record_set.instance_id}"
        instance = record_set.fetch(path)
        instance["title"] = f"{record_set.tag}-updated"
        client = self._client(server_config)
        injector = inject(_status(503), times=2, path_contains=path)
        with client:
            client.folio_put(path, instance, idempotent=True)
        assert injector.injected == 2
        assert record_set.fetch(path)["title"] == f"{record_set.tag}-updated"

    def test_put_without_idempotent_is_not_retried(self, server_config, record_set, inject):
        path = f"/holdings-storage/holdings/{record_set.holdings_id}"
        holdings = record_set.fetch(path)
        holdings["copyNumber"] = "changed"
        client = self._client(server_config)
        injector = inject(_status(503), times=1, path_contains=path)
        with client:
            with pytest.raises(FolioServiceUnavailableError):
                client.folio_put(path, holdings)
        assert injector.injected == 1
        assert "copyNumber" not in record_set.fetch(path)

    @pytest.mark.asyncio
    async def test_async_idempotent_put_updates_the_item(self, server_config, record_set, inject):
        path = f"/item-storage/items/{record_set.item_id}"
        item = record_set.fetch(path)
        item["itemLevelCallNumber"] = f"{record_set.tag}-cn"
        client = self._client(server_config)
        injector = inject(_status(504), times=1, path_contains=path)
        async with client:
            await client.folio_put_async(path, item, idempotent=True)
        assert injector.injected == 1
        assert record_set.fetch(path)["itemLevelCallNumber"] == f"{record_set.tag}-cn"

    def test_idempotent_delete_is_retried(self, server_config, record_set, inject):
        loan_type_id = record_set.create("/loan-types", {"name": f"{record_set.tag}-delete"})
        path = f"/loan-types/{loan_type_id}"
        client = self._client(server_config)
        injector = inject(_status(502), times=2, path_contains=path)
        with client:
            client.folio_delete(path, idempotent=True)
        assert injector.injected == 2
        record_set.forget("/loan-types", loan_type_id)
        with pytest.raises(FolioResourceNotFoundError):
            record_set.fetch(path)

    def test_deleting_a_missing_record_returns_none(self, server_config, record_set):
        loan_type_id = record_set.create("/loan-types", {"name": f"{record_set.tag}-twice"})
        path = f"/loan-types/{loan_type_id}"
        with FolioClient(**server_config) as client:
            client.folio_delete(path)
            record_set.forget("/loan-types", loan_type_id)
            assert client.folio_delete(path) is None  # already gone: logged, not raised


class TestPerformanceAndLimits:
    """Test performance characteristics and limits."""

    def test_concurrent_requests(self, server_config):
        """Test concurrent request handling."""
        async def make_requests():
            async with FolioClient(**server_config) as client:
                # Make multiple concurrent requests
                tasks = [
                    client.folio_get_async("/users", query_params={"limit": 5}),
                    client.folio_get_async("/instance-storage/instances", query_params={"limit": 5}),
                    client.folio_get_async("/holdings-storage/holdings", query_params={"limit": 5}),
                ]
                results = await asyncio.gather(*tasks, return_exceptions=True)

                # Check that all requests completed (successfully or with known errors)
                for result in results:
                    assert result is not None

        asyncio.run(make_requests())

    def test_timeout_configuration(self, server_config):
        """Test custom timeout configuration."""
        config_with_timeout = server_config.copy()
        config_with_timeout["timeout"] = 30.0  # 30 second timeout

        with FolioClient(**config_with_timeout) as client:
            # Test that client works with custom timeout
            users = client.folio_get("/users", query_params={"limit": 5})
            assert "users" in users

    @pytest.mark.slow(reason="May take time due to large dataset")
    def test_get_large_dataset_id_offset(self):
        """Test getting a large dataset with id-offset pagination."""
        with FolioClient(**BUGFEST_CONFIG) as folio_client:
            instance_count = 0
            for instance in folio_client.folio_get_all("/instance-storage/instances", "instances", limit=1000):
                instance_count += 1
                if instance_count >= 1500000:
                    break

            assert instance_count >= 1500000

if __name__ == "__main__":
    # Run integration tests directly
    pytest.main([
        __file__,
        "--run-integration",
        "-v",
        "--tb=short"
    ])
