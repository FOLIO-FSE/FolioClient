# Migration Guide

## Upgrading from 1.x to 2.0

FolioClient 2.0 replaces the `httpx` dependency with [`httpx2`](https://github.com/pydantic/httpx2) and reworks how retries are configured. There is no compatibility period, so code that touches `httpx` directly, or that relied on the 1.x retry settings, needs small changes.

Most scripts that only call `FolioClient` methods (`folio_get`, `folio_post`, `folio_get_all` and so on) need no code changes beyond the exception names below.

### Upgrade checklist

1. **Upgrade the package**: `pip install --upgrade folioclient`. It installs `httpx2>=2.18.1`; `httpx` is no longer a dependency.
2. **Replace `httpx` with `httpx2`** in your own code: imports, exception handling, timeouts and type hints (see [HTTP client](#http-client-httpx-to-httpx2)).
3. **Check TLS settings** if you use a private certificate authority (see [TLS](#tls-certificate-verification)).
4. **Review your retry settings** if you set any `FOLIOCLIENT_*` or legacy retry environment variables (see [Retries](#retries)). Look for a `DeprecationWarning` when your script starts.
5. **Review log filters** that match the old retry logger name (see [Logging](#logging)).
6. **Run your scripts against a test tenant** before using 2.0 in production.

### HTTP client: httpx to httpx2

| 1.x | 2.0 |
|-----|-----|
| `import httpx` | `import httpx2` |
| `except httpx.HTTPStatusError` | `except httpx2.HTTPStatusError` |
| `except httpx.ConnectError` | `except httpx2.ConnectError` |
| `httpx.Timeout(10.0)` | `httpx2.Timeout(10.0)` |
| `httpx.Client` / `httpx.AsyncClient` | `httpx2.Client` / `httpx2.AsyncClient` |

`get_folio_http_client()` and `get_folio_http_client_async()` now return `httpx2` clients, and `FolioAuth` is an `httpx2.Auth` subclass. FOLIO exceptions such as `FolioBadGatewayError` derive from the `httpx2` exception classes, so existing `except FolioXError` handlers keep working.

```python
# before
import httpx
from folioclient import FolioClient

folio = FolioClient(..., timeout=httpx.Timeout(10.0))
try:
    folio.folio_get("/users")
except httpx.HTTPStatusError as e:
    print(e.response.status_code)

# after
import httpx2
from folioclient import FolioClient

folio = FolioClient(..., timeout=httpx2.Timeout(10.0))
try:
    folio.folio_get("/users")
except httpx2.HTTPStatusError as e:
    print(e.response.status_code)
```

:::{important}
Passing an `httpx.Timeout` object to `timeout=` raises a clear `TypeError`. Pass an `httpx2.Timeout`, a float, or a dict instead.
:::

### TLS certificate verification

With `ssl_verify=True` (the default), FolioClient 2.0 verifies certificates against the **operating system trust store**, not the `certifi` bundle. `SSL_CERT_FILE` and `SSL_CERT_DIR` are still honored.

- If you use a **private CA**, pass a custom context as before:

  ```python
  import ssl

  ctx = ssl.create_default_context(cafile="/path/to/ca-bundle.pem")
  folio = FolioClient(..., ssl_verify=ctx)
  ```

- Verifying through the operating system trust store can add some startup overhead when you create multiple clients. See [TLS startup overhead](performance.md#tls-startup-overhead).

- On **Python 3.13 and later**, `httpx2` also applies stricter certificate validation, so a certificate that was accepted before may be rejected. If you see new certificate errors after upgrading, check the certificate chain first.

### Retries

Retry handling was reworked around a single `RetryPolicy`. Retries are still **off by default**, with one exception: a retryable response (by default 429, 502, 503 or 504) that carries `Retry-After` is retried up to `retry_after_retries` (default 5) times even when `max_retries` is 0. Set `retry_after_retries=0` to restore the old behavior. See the [Retry Configuration](retry_configuration.md) guide for the full reference.

#### What changed

- Configure retries per client with `FolioClient(..., retry_policy=RetryPolicy(...))`, or with environment variables. Variables are read **when the client is created**, not when `folioclient` is imported.
- More failures are retried: timeouts, read/write errors and HTTP 429 (honoring `Retry-After`), in addition to connection errors and 502/503/504.
- Connection errors were **not actually retried** by `folio_get` in 1.x because of an exception-translation bug. They are now.
- The backoff defaults changed (see below).
- 401 and 403 handling now lives entirely in the authentication flow. Auth retries no longer multiply with server retries.

#### New backoff defaults

| Setting | 1.x | 2.0 |
|---------|-----|-----|
| Retries enabled | No | No |
| Initial delay | 10s | **5s** |
| Factor | 3 | 3 |
| Maximum wait | unlimited | **300s** (also caps `Retry-After`) |
| Jitter | none | **25%** |

If you depend on the old timing, set it explicitly:

```python
RetryPolicy(max_retries=3, initial_delay=10, factor=3, max_wait=float("inf"), jitter=0)
```

#### Environment variables

| 1.x variable | 2.0 |
|--------------|-----|
| `FOLIOCLIENT_MAX_SERVER_ERROR_RETRIES` | Unchanged |
| `FOLIOCLIENT_SERVER_ERROR_RETRY_DELAY` | Unchanged (default is now `5.0`) |
| `FOLIOCLIENT_SERVER_ERROR_RETRY_FACTOR` | Unchanged |
| `FOLIOCLIENT_SERVER_ERROR_MAX_WAIT` | Unchanged (default is now `300`) |
| — | New: `FOLIOCLIENT_SERVER_ERROR_RETRY_JITTER` |
| — | New: `FOLIOCLIENT_RETRY_STATUS_CODES` |
| — | New: `FOLIOCLIENT_RETRY_AFTER_RETRIES` |
| `FOLIOCLIENT_FORBIDDEN_RETRY_DELAY` | Unchanged |
| `FOLIOCLIENT_MAX_AUTH_ERROR_RETRIES` | **Removed** |
| `FOLIOCLIENT_AUTH_ERROR_RETRY_DELAY` | **Removed** |
| `FOLIOCLIENT_AUTH_ERROR_RETRY_FACTOR` | **Removed** |
| `FOLIOCLIENT_AUTH_ERROR_MAX_WAIT` | **Removed** |
| `SERVER_ERROR_RETRIES_MAX` | **Removed**. Use `FOLIOCLIENT_MAX_SERVER_ERROR_RETRIES` |
| `SERVER_ERROR_RETRY_DELAY` | **Removed**. Use `FOLIOCLIENT_SERVER_ERROR_RETRY_DELAY` |
| `SERVER_ERROR_RETRY_FACTOR` | **Removed**. Use `FOLIOCLIENT_SERVER_ERROR_RETRY_FACTOR` |
| `AUTH_ERROR_RETRIES_MAX`, `AUTH_ERROR_RETRY_DELAY`, `AUTH_ERROR_RETRY_FACTOR` | **Removed** |

Removed variables are ignored. Setting one emits a `DeprecationWarning`. By default, Python hides `DeprecationWarning` outside of `__main__` and test runs, so run your script once with `python -W default::DeprecationWarning your_script.py` to see them.

#### 403 handling is different

In 1.x, setting `FOLIOCLIENT_MAX_AUTH_ERROR_RETRIES` made a 403 retry several times with exponential backoff and a fresh login between attempts. That option is gone. In 2.0 a 403 is replayed **once** after `FOLIOCLIENT_FORBIDDEN_RETRY_DELAY` seconds (default `1.0`), with no re-login.

FOLIO's Keycloak integration often reports transient backend errors as 403, so if you relied on the multi-attempt behavior you may see more 403 failures during outages. A longer single delay can help:

```bash
export FOLIOCLIENT_FORBIDDEN_RETRY_DELAY=5
```

If your FOLIO platform passes real error statuses through instead of masking them as 403, create the client with `retry_forbidden=False` to stop replaying 403s. On such a platform, transient failures arrive as 5xx and are only retried if you configure a `RetryPolicy` (retries are off by default), so check that you are not depending on the old 403 replay to absorb them. See [Retry Configuration](retry_configuration.md).

#### Removed functions and classes

These were importable from `folioclient.decorators` and are removed. Importing them raises `ImportError`.

| Removed | Replacement |
|---------|-------------|
| `folio_retry_on_server_error` | `folioclient.retry.retry_transient` |
| `folio_retry_on_auth_error` | None. Handled by `FolioAuth` |
| `folio_retry_all_errors` | `folioclient.retry.retry_transient` |
| `should_retry_server_error` | `folioclient.retry.is_transient` |
| `should_retry_auth_error`, `auth_refresh_callback` | None |
| `ServerErrorRetryCondition`, `AuthErrorRetryCondition` | None |
| `get_server_retry_config`, `get_auth_retry_config` | `RetryPolicy` and `RetryPolicy.from_env()` |

If you subclass `FolioClient` and decorated your own methods, replace `@folio_retry_on_server_error` (and `@folio_retry_on_auth_error`) with `@retry_transient`. See [Custom Methods with Retry Protection](retry_configuration.md#custom-methods-with-retry-protection).

```python
# before
from folioclient.decorators import folio_retry_on_server_error, folio_retry_on_auth_error


class MyClient(FolioClient):
    @folio_retry_on_server_error
    @folio_retry_on_auth_error
    def my_get(self): ...


# after
from folioclient.retry import retry_transient


class MyClient(FolioClient):
    @retry_transient
    def my_get(self): ...
```

#### Setting environment variables in code

Because the policy is read when the client is created, set variables **before** constructing the client, or pass a `RetryPolicy` instead:

```python
# before (worked at any time, per call)
client = FolioClient(...)
os.environ["FOLIOCLIENT_MAX_SERVER_ERROR_RETRIES"] = "3"  # no effect in 2.0

# after
client = FolioClient(..., retry_policy=RetryPolicy(max_retries=3))
```

### Logging

Retry messages are now logged by `folioclient.retry` (previously `folioclient.decorators`) at `INFO`, one line per retry:

```
INFO:folioclient.retry:Retrying FolioClient.folio_get in 5.7s (attempt 1) after FolioBadGatewayError: ...
```

The per-attempt `DEBUG` message from 1.x ("Finished call to ... this was the 1st time calling it") was removed. Update any log filters or alerts that match the old logger name or message text.

### Bug fixes

- A `RemoteProtocolError` (dropped connection) is now retried once on the same client, and the client is rebuilt only if that fails too, without closing it under other requests. Unflagged writes are no longer replayed. (The async client attribute fix was also in 1.1.2.)
- Connection errors and timeouts are retried by `folio_get` and `login` when retries are enabled.

## Upgrading from 0.x to 1.0

See the {doc}`changelog <changelog>` for the 1.0.0 release notes, which cover the cookie-based authentication, the FOLIO exception hierarchy, the async API, and the deprecated Okapi-era properties (`okapi_url`, `okapi_headers`, `okapi_token`, `folio_token_expires`).
