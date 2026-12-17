# FolioClient
![test and lint](https://github.com/folio-fse/FolioClient/actions/workflows/python-package.yml/badge.svg)    
FolioClient is a modern, async-capable Python library that provides a comprehensive interface to FOLIO Library Systems Platform APIs. Built on [httpx2](https://github.com/pydantic/httpx2) with robust authentication, automatic token management, and full support for both synchronous and asynchronous operations.

## What's new in 2.0

FolioClient 2.0 replaces `httpx` with `httpx2` and refactors retries. Some of the fixes were also released for 1.x, so the table shows where each change is available:

| Change | 2.0 | In 1.x |
|--------|-----|--------|
| `httpx2` replaces `httpx` (breaking) | ✅ | No |
| Per-client `RetryPolicy` (`retry_policy=`), read when the client is created instead of at import time | ✅ | No |
| New backoff defaults (5s initial delay, 300s cap, 25% jitter) | ✅ | No |
| A response with `Retry-After` is retried even with retries off (`retry_after_retries`) | ✅ | No |
| Timeouts, read/write errors and 429 are retried; connection errors are now retried by `folio_get` | ✅ | No |
| Opt-in retries for writes (`idempotent=True`), configurable `status_codes` | ✅ | No |
| `retry_forbidden=` turns off the one-time 403 replay | ✅ | No |
| Retry settings are validated, and a bad `FOLIOCLIENT_*` value names the variable | ✅ | No |
| A dropped keep-alive connection is retried on the same client, without closing it under other callers | ✅ | v1.1.4 |
| The async client is rebuilt under the right attribute after a dropped connection | ✅ | v1.1.2 (superseded by the line above) |
| Deleting a record that is already gone (404) returns `None` | ✅ | v1.1.3 |

Everything else in this README was already available in 1.x. Headings say which release introduced a feature where it matters. The breaking changes are listed under **Backwards-Incompatible Changes (v2.0.0)** below and in the [migration guide](docs/migration.md).

## Features

### 🚀 **Modern Async Architecture (New in v1.0.0)**
* **Full async/await support** - All API methods now have async counterparts for high-performance concurrent operations
* **httpx2-based** - Modern HTTP client with connection pooling and sync and async support (replaced `httpx` in 2.0)
* **Context manager support** - Proper resource cleanup with `async with` syntax

### 🔐 **Enhanced Authentication**
* **Cookie-based authentication** - Improved session management with automatic cookie handling
* **RTR (Refresh Token Rotation) support** - Seamless token refresh without re-authentication
* **Multi-tenant ECS support** - Easy tenant switching in consortial environments
* **Automatic token lifecycle management** - Tokens refreshed transparently when needed

### 📡 **Comprehensive API Coverage**
* **Complete REST operations** - GET, POST, PUT, DELETE with both sync and async variants
* **Intelligent pagination** - `folio_get_all()` automatically handles large result sets
* **CQL query support** - Full Contextual Query Language support for complex searches
* **Flexible response handling** - Extract specific keys or work with full responses

### 🏗️ **Developer Experience**
* **Pre-configured HTTP clients** - `get_folio_http_client()` and `get_folio_http_client_async()` for advanced use cases
* **Cached reference data** - Common inventory data cached as properties for performance
* **JSON Schema validation** - Latest FOLIO schemas fetched automatically
* **FOLIO-specific exceptions** - Meaningful error types (FolioAuthenticationError, FolioValidationError, etc.)
* **Configurable retry logic (reworked in 2.0)** - Opt-in exponential backoff with jitter and `Retry-After` support, built on [tenacity](https://github.com/jd/tenacity) and configured per client with a `RetryPolicy`
* **Granular timeout control** - Configure connection, read, write, and pool timeouts via environment variables or constructor

## Installing

**Requirements:** Python 3.11+ (v1.1.0+)

```bash
pip install folioclient
```

```bash
uv pip install folioclient  # Using uv (recommended)
```

**For experimental performance improvements:**
```bash
pip install folioclient[orjson]  # Experimental: faster JSON processing
```

**For development:**
```bash
git clone https://github.com/FOLIO-FSE/FolioClient.git
cd FolioClient
uv sync  # Install with development dependencies
```

## Basic Usage

### Create a new FolioClient instance
```Python
import os
from folioclient import FolioClient

fc = FolioClient(
    "https://folio-snapshot-okapi.dev.folio.org",
    "diku",
    "diku_admin",
    os.environ.get("FOLIO_PASSWORD"),
)  # Best Practice: use an environment variable to store your passwords
```

### Query an endpoint in FOLIO
```Python
from folioclient import FolioAuthenticationError, FolioResourceNotFoundError

try:
    # Basic query, limit=100
    instances = fc.folio_get(
        "/instance-storage/instances", key="instances", query_params={"limit": 100}
    )

    # mod-search query for all instances without holdings records, expand all sub-objects
    instance_search = fc.folio_get(
        "/search/instances",
        key="instances",
        query='cql.allRecords=1 not holdingsId=""',
        query_params={"expandAll": True, "limit": 100},
    )
except FolioAuthenticationError:
    print("🔐 Authentication failed - check your credentials")
except FolioResourceNotFoundError:
    print("📂 Endpoint not found - check your FOLIO version")
```
> NOTE: mod-search has a hard limit of 100, with a maximum offset of 900 (will only return the first 1000)

### 🆕 **Async API Operations (New in v1.0.0)**
```Python
import asyncio
from folioclient import FolioClient


async def main():
    async with FolioClient(
        "https://folio-snapshot-okapi.dev.folio.org",
        "diku",
        "diku_admin",
        os.environ.get("FOLIO_PASSWORD"),
    ) as fc:
        # Async queries for better performance
        instances = await fc.folio_get_async(
            "/instance-storage/instances", key="instances", query_params={"limit": 100}
        )

        # Process multiple requests concurrently
        tasks = [
            fc.folio_get_async(
                "/instance-storage/instances", query_params={"offset": i * 100, "limit": 100}
            )
            for i in range(10)
        ]
        results = await asyncio.gather(*tasks)

        # Async bulk operations
        async for instance in fc.folio_get_all_async(
            "/instance-storage/instances", key="instances"
        ):
            # Process each instance as it's fetched
            print(f"Processing instance: {instance['title']}")


# Run the async function
asyncio.run(main())
```

### Get all records matching a query without retrieving all records at once
```Python
# Get all instances. When performing this operation, you should sort results by id to avoid random reordering of results
get_all_instances = fc.folio_get_all(
    "/instance-storage/instances", key="instances", limit=1000, query="cql.allRecords=1 sortBy id"
)

"""
Now you can iterate over get_all_instances, and FolioClient will retrieve them in batches of 1000, 
yielding each record until all records matching the query are retrieved.
"""
for instance in get_all_instances:
    ...
```

### 🔧 **Convenience Methods for FOLIO HTTP Operations**
FolioClient provides both **synchronous** and **asynchronous** methods for all standard HTTP operations:

```Python
# Synchronous operations
instance = instances[0]
put_response = fc.folio_put(f"/instance-storage/instances/{instance['id']}", payload=instance)
post_response = fc.folio_post("/users", payload=new_user)
delete_response = fc.folio_delete(f"/users/{user_id}")

# 🆕 Asynchronous operations (New in v1.0.0)
put_response = await fc.folio_put_async(
    f"/instance-storage/instances/{instance['id']}", payload=instance
)
post_response = await fc.folio_post_async("/users", payload=new_user)
delete_response = await fc.folio_delete_async(f"/users/{user_id}")

# Concurrent operations for better performance
tasks = [
    fc.folio_put_async(f"/instance-storage/instances/{inst['id']}", payload=inst)
    for inst in instances_to_update
]
results = await asyncio.gather(*tasks)
```

### 🆕 **Custom Request Headers (New in v1.0.13)**
Every `folio_get`, `folio_put`, `folio_post`, and `folio_delete` method (and their `_async` and `folio_get_all*` counterparts) accepts an optional `headers` keyword argument. These headers are sent in addition to the standard FOLIO authentication/tenant headers on that single request - they are not stored on the client or applied to any other calls. This is useful for APIs that require additional context via headers, such as `mod-custom-fields`, which scopes custom fields to a module via the `x-okapi-module-id` header:

```Python
# mod-custom-fields requires an x-okapi-module-id header to scope custom fields
custom_fields = fc.folio_get(
    "/custom-fields", key="customFields", headers={"x-okapi-module-id": "mod-users-3.14.2"}
)

# Also supported on write operations and their async/paginated counterparts
await fc.folio_post_async(
    "/custom-fields", payload=new_custom_field, headers={"x-okapi-module-id": "mod-users-3.14.2"}
)
```

## 🔐 Enhanced Authentication & Token Management

### Automatic Token Lifecycle
FolioClient v1.0.0 introduces **cookie-based authentication** with automatic token refresh. Your auth token is managed transparently with RTR (Refresh Token Rotation) support:

```Python
# The token is accessible as a property of the FolioClient instance
auth_token = fc.access_token
print(auth_token)
# eyJhbGciOiJSUzI1NiIsInR5cCIgOiAiSldUIiwia2lkIiA6ICJNQXJBbm10WUV2azV6TTdtQ3puMmIzZDJlZ1NsNk5rZUsxRjBaV1cxd1d3In0...

# Headers automatically include valid auth tokens
print(fc.folio_headers)
# {'x-okapi-tenant': 'diku', 'x-okapi-token': 'eyJhbGciOiJSUzI1NiIs...', 'content-type': 'application/json'}
```

### 🆕 **Using Pre-configured httpx2 Clients (Since v1.0.0; httpx2 clients in v2.0)**
For advanced scenarios, get pre-configured httpx2 clients with built-in FOLIO authentication:

```Python
# Synchronous client
with fc.get_folio_http_client() as client:
    response = client.get("/instance-storage/instances?limit=10")
    instances = response.json()

# Asynchronous client
async with fc.get_folio_http_client_async() as client:
    response = await client.get("/instance-storage/instances?limit=10")
    instances = response.json()

    # Perform multiple concurrent requests
    tasks = [
        client.get(f"/instance-storage/instances/{instance_id}") for instance_id in instance_ids
    ]
    responses = await asyncio.gather(*tasks)
```

The pre-configured clients include:
- ✅ **Automatic authentication** with cookie-based sessions
- ✅ **Automatic 401 and 403 handling** - an expired or rejected token is refreshed and the request replayed (the backoff retries in [Built-in Retry Logic](#built-in-retry-logic) apply to FolioClient's own methods, not to these clients)
- ✅ **Proper FOLIO headers** (tenant, content-type)
- ✅ **Base URL configuration** - just use relative paths
- ✅ **SSL verification** settings from your FolioClient instance

## 🚨 **FOLIO Exception System (New in v1.0.0)**

FolioClient v1.0.0 introduces a comprehensive **FOLIO-specific exception hierarchy** that provides semantic context for different types of errors encountered when working with FOLIO APIs.

### Exception Hierarchy
All FOLIO exceptions inherit from `FolioError` and preserve the original httpx2 exception information:

```Python
from folioclient import (
    # Base exceptions
    FolioError,
    FolioClientClosed,
    # Connection errors
    FolioConnectionError,
    FolioSystemUnavailableError,
    FolioTimeoutError,
    # 4xx Client errors
    FolioAuthenticationError,  # 401 - Invalid credentials/expired tokens
    FolioPermissionError,  # 403 - Insufficient permissions
    FolioResourceNotFoundError,  # 404 - Resource doesn't exist
    FolioValidationError,  # 422 - Data validation failures
    FolioDataConflictError,  # 409 - Optimistic locking, duplicates
    # 5xx Server errors
    FolioInternalServerError,  # 500 - Unexpected server errors
    FolioBadGatewayError,  # 502 - Invalid module responses
    FolioServiceUnavailableError,  # 503 - Temporary unavailability
    FolioGatewayTimeoutError,  # 504 - Module response timeouts
)
```

### Automatic Exception Handling
**All FolioClient HTTP convenience methods automatically convert httpx2 exceptions to appropriate FOLIO exceptions:**

```Python
try:
    # This will automatically raise FOLIO-specific exceptions
    users = fc.folio_get("/users", query_params={"limit": 1000})
    
except FolioAuthenticationError:
    print("🔐 Authentication failed - check credentials or token expiry")
    
except FolioPermissionError:
    print("🚫 Insufficient permissions for this operation")
    
except FolioResourceNotFoundError:
    print("📂 Resource not found - check endpoint or record ID")
    
except FolioValidationError as e:
    print(f"📋 Data validation failed: {e}")
    
except FolioInternalServerError:
    print("🔥 FOLIO server error - try again later")
    
except FolioConnectionError:
    print("🌐 Network connectivity issue")
```

### Exception Information
FOLIO exceptions preserve all original request/response information:

```Python
try:
    fc.folio_post("/users", payload=invalid_user_data)
    
except FolioValidationError as e:
    print(f"Status: {e.response.status_code}")
    print(f"Error details: {e.response.text}")
    print(f"Request URL: {e.request.url}")
    print(f"Original cause: {e.__cause__}")  # Original httpx2 exception
```

### Custom Exception Handling with Decorator
For custom functions, use the `@folio_errors` decorator to automatically convert exceptions:

```Python
from folioclient.exceptions import folio_errors
from folioclient import FolioAuthenticationError
import httpx2


@folio_errors
def custom_folio_request():
    # Any httpx2.HTTPStatusError will be converted to appropriate FOLIO exception
    response = httpx2.get("https://folio-instance.org/some-endpoint")
    response.raise_for_status()
    return response.json()


# Usage
try:
    data = custom_folio_request()
except FolioAuthenticationError:
    print("Authentication issue in custom request")
```

## Built-in Retry Logic
**Reworked in 2.0.** In 1.x, retries were tenacity decorators configured by environment variables that were read when `folioclient` was imported. In 2.0 they are configured per client with a `RetryPolicy` (see [What's new in 2.0](#whats-new-in-20)). Retries are handled in three separate places:

- **Authentication** (`FolioAuth`): a 401 refreshes the token and replays the request once; a 403 (often a masked transient error from FOLIO's Keycloak integration) is replayed once after a short delay (`FOLIOCLIENT_FORBIDDEN_RETRY_DELAY`, default 1s).
- **Stale connections**: a `RemoteProtocolError` (a pooled connection the server closed) is retried once, immediately, on the same client; if that fails too, the client is rebuilt for one last try. Writes are replayed this way only with `idempotent=True`.
- **Transient failures** (opt-in, powered by **tenacity**): connection errors, timeouts, and 429/502/503/504 responses are retried with exponential backoff. This applies to `login`/`async_login` and `folio_get`/`folio_get_async`. A `Retry-After` header on a retryable response is honored (capped by the max wait), and such a response is retried up to `retry_after_retries` times (default 5) even when `max_retries` is 0, so a long-running job rides out a sidecar restart.
- **Writes** (`folio_post`, `folio_put`, `folio_delete`, and their async versions) are not retried unless you pass `idempotent=True` for a call that is safe to repeat. The one exception is a module sidecar's 503 whose body shows it never forwarded the request, which is retried without the flag.

Configure the backoff with a `RetryPolicy`, per client:

```python
from folioclient import FolioClient, RetryPolicy

folio = FolioClient(
    ...,
    retry_policy=RetryPolicy(max_retries=3, initial_delay=5, factor=3, max_wait=300, jitter=0.25),
)
```

or with environment variables (read when the client is created):

```bash
FOLIOCLIENT_MAX_SERVER_ERROR_RETRIES=3   # (default: 0 - no retries)
FOLIOCLIENT_SERVER_ERROR_RETRY_DELAY=5.0 # (default: 5 seconds initial delay)
FOLIOCLIENT_SERVER_ERROR_RETRY_FACTOR=3.0 # (default: 3x exponential backoff: 5s, 15s, 45s, ...)
FOLIOCLIENT_SERVER_ERROR_MAX_WAIT=300 # (default: 300 seconds; also caps Retry-After. "unlimited"/"inf"/"none" for no cap)
FOLIOCLIENT_SERVER_ERROR_RETRY_JITTER=0.25 # (default: each wait is lengthened by up to 25% at random; 0 disables)
FOLIOCLIENT_RETRY_AFTER_RETRIES=5 # (default; retries allowed when the server sends Retry-After, even if max retries is 0. 0 = off)
FOLIOCLIENT_RETRY_STATUS_CODES=429,502,503,504 # (default; HTTP statuses to retry. Empty = connection errors/timeouts only. 401/403 not allowed)
```

To retry a different set of HTTP statuses, pass `status_codes`, for example `RetryPolicy(max_retries=3, status_codes={503})` to retry only 503 or `{500, 502, 503, 504}` to include 500. Once retries are enabled, connection errors and timeouts are retried whatever `status_codes` says.

## Timeout Configuration
Available since v1.0.0. In 2.0, pass an `httpx2.Timeout` (an `httpx.Timeout` raises a `TypeError`).

FolioClient provides granular timeout control for HTTP connections. Configure using environment variables or constructor parameters:

```bash
# Environment variables for global timeout configuration:
FOLIOCLIENT_CONNECT_TIMEOUT=30.0 # (default: None - unlimited)
FOLIOCLIENT_READ_TIMEOUT=300.0 # (default: None - unlimited)  
FOLIOCLIENT_WRITE_TIMEOUT=30.0 # (default: None - unlimited)
FOLIOCLIENT_POOL_TIMEOUT=10.0 # (default: None - unlimited)

# Legacy timeout support:
FOLIOCLIENT_HTTP_TIMEOUT=60 # (applies to all timeout types, default: None - unlimited)
```
```python
# Constructor timeout configuration:
from folioclient import FolioClient
import httpx2

# No timeout parameter - uses environment variables if set
client = FolioClient(
    "https://folio.example.com",
    "tenant",
    "user",
    "pass",
    # Will use FOLIOCLIENT_*_TIMEOUT environment variables
)

# Explicit timeout=None - ignores all environment variables
client = FolioClient(
    "https://folio.example.com",
    "tenant",
    "user",
    "pass",
    timeout=None,  # Forces httpx2 defaults, ignores environment
)

# Single timeout value
client = FolioClient("https://folio.example.com", "tenant", "user", "pass", timeout=60.0)

# Granular timeout dictionary
client = FolioClient(
    "https://folio.example.com",
    "tenant",
    "user",
    "pass",
    timeout={"connect": 15.0, "read": 180.0, "write": 30.0, "pool": 10.0},
)

# httpx2.Timeout object
timeout_obj = httpx2.Timeout(connect=15.0, read=180.0, write=30.0, pool=10.0)
client = FolioClient("https://folio.example.com", "tenant", "user", "pass", timeout=timeout_obj)
```

## Custom HTTP Requests with FOLIO Headers
For custom HTTP implementations, access FOLIO headers with valid auth tokens:

```Python
import requests
import aiohttp
import asyncio

# Synchronous with requests
with requests.Session() as session:
    response = session.get(
        fc.gateway_url + "/instance-storage/instances", headers=fc.folio_headers
    )
    response.raise_for_status()
    instances = response.json()


# Asynchronous with aiohttp
async def fetch_with_aiohttp():
    async with aiohttp.ClientSession(headers=fc.folio_headers) as session:
        async with session.get(fc.gateway_url + "/instance-storage/instances") as response:
            response.raise_for_status()
            return await response.json()


instances = asyncio.run(fetch_with_aiohttp())
```

## 🌐 **Enhanced ECS (Consortial) Support**
FolioClient v1.0.0 and later provide improved support for FOLIO ECS (consortial) environments:

```Python
# Check if connected to ECS environment
if fc.is_ecs:
    print(f"Consortium: {fc.ecs_consortium['name']}")
    print(f"Members: {[member['name'] for member in fc.ecs_members]}")

# Switch between tenants seamlessly
print(f"Current tenant: {fc.tenant_id}")  # 'cs01'

# Switch to member tenant
fc.tenant_id = "cs01m0001"
print(f"Switched to: {fc.tenant_id}")  # 'cs01m0001'

# Reset back to original tenant
del fc.tenant_id
print(f"Back to: {fc.tenant_id}")  # 'cs01'

# All API calls automatically use the correct tenant context
instances = fc.folio_get("/instance-storage/instances", query_params={"limit": 10})
```

## ⚠️ **Backwards-Incompatible Changes and Deprecations (v1.0.0)**

FolioClient v1.0.0 introduces several backwards-incompatible changes. Please review before upgrading:

### Major Changes
- **Python 3.10+ required** - Dropped support for Python 3.8 and 3.9 (v1.1.0 later raised the minimum to Python 3.11)
- **Timeout parameter behavior** - The `timeout` parameter now distinguishes between `None` (explicit no timeout) and unset (use environment defaults)
- **Property return types** - Some properties now return different object types for better type safety

### Deprecated Properties
- **`http_timeout` property** - Now returns a timeout object (`httpx.Timeout` in 1.x, `httpx2.Timeout` in 2.0) instead of the original parameter value. Will be removed in future release.
- **`okapi_url` property** - Use `gateway_url` instead
- **`okapi_headers` property** - Use `folio_headers` instead
- **`okapi_token` property** - Use `access_token` instead
- **`folio_token_expires` property** - Use `access_token_expires` instead

### Removed methods
- `get_random_objects`

## ⚠️ **Backwards-Incompatible Changes (v2.0.0)**

FolioClient v2.0.0 replaces `httpx` with [`httpx2`](https://github.com/pydantic/httpx2) and reworks retry handling. There is no compatibility period. See the [CHANGELOG](CHANGELOG.md) for full details.

### httpx → httpx2
- **Dependency** - `httpx` is replaced by `httpx2>=2.18.1`. `get_folio_http_client()` and `get_folio_http_client_async()` return `httpx2.Client` / `httpx2.AsyncClient`, and `FolioAuth` is an `httpx2.Auth` subclass.
- **Exceptions** - Change `except httpx.X` to `except httpx2.X` (for example `httpx2.HTTPStatusError`, `httpx2.ConnectError`). FOLIO exceptions derive from the `httpx2` classes.
- **Timeouts** - Pass an `httpx2.Timeout`, a float, or a dict. Passing an `httpx.Timeout` raises a `TypeError`.
- **TLS** - `ssl_verify=True` now uses the operating system trust store instead of the `certifi` bundle (`SSL_CERT_FILE` / `SSL_CERT_DIR` are still honored). A custom `ssl.SSLContext` still works for private CAs. On Python 3.13+, `httpx2` also applies stricter certificate validation.

```python
# before
import httpx

folio = FolioClient(..., timeout=httpx.Timeout(10.0))
# after
import httpx2

folio = FolioClient(..., timeout=httpx2.Timeout(10.0))
```

### Retries
- **`RetryPolicy`** - Retry behavior is configured with a single `RetryPolicy`, passed as `FolioClient(..., retry_policy=...)` or built from environment variables when the client is created. Retries are still off by default, except that a response carrying `Retry-After` is retried (`retry_after_retries`, default 5). See [Built-in Retry Logic](#built-in-retry-logic).
- **New backoff defaults** - 5s initial delay (was 10s), waits capped at 300s (was unlimited; the cap also applies to `Retry-After`), and 25% random jitter.
- **Opt-in write retries** - `folio_post`, `folio_put`, `folio_delete` (and async) accept `idempotent=True` to be retried with the client's `RetryPolicy`. They are not retried otherwise, except after a module sidecar's 503 that shows it never forwarded the request.
- **Configurable status codes** - `RetryPolicy(status_codes=...)` or `FOLIOCLIENT_RETRY_STATUS_CODES` choose which HTTP statuses are retried (default 429, 502, 503, 504).
- **More failures are retried** - Timeouts, read/write errors, and 429 (honoring `Retry-After`), in addition to connection errors and 502/503/504. Connection errors previously were not retried by `folio_get` at all.
- **Auth retries** - 401/403 handling lives entirely in `FolioAuth` (one token refresh and replay for 401, one delayed replay for 403), so auth retries no longer multiply with server retries.

### Removed
- **Decorators and helpers** - `folio_retry_on_server_error`, `folio_retry_on_auth_error`, `folio_retry_all_errors`, `should_retry_server_error`, `should_retry_auth_error`, `ServerErrorRetryCondition`, `AuthErrorRetryCondition`, `auth_refresh_callback`, `get_server_retry_config`, `get_auth_retry_config`
- **Environment variables** - The `FOLIOCLIENT_*_AUTH_ERROR_*` variables and the legacy un-prefixed `SERVER_ERROR_*` / `AUTH_ERROR_*` variables are ignored. Setting one emits a `DeprecationWarning`.

For detailed usage and migration guidance, see the [documentation](https://folioclient.readthedocs.io).
