# Retry Configuration

FolioClient handles transient failures in three independent places. It helps to know which one you are configuring.

| Layer | Handles | Configurable | On by default |
|-------|---------|--------------|---------------|
| **Authentication flow** (`FolioAuth`) | 401 (token rejected) and 403 (often a masked transient error) | The 403 delay (`FOLIOCLIENT_FORBIDDEN_RETRY_DELAY`) and whether a 403 is replayed (`retry_forbidden=`); 401 handling is fixed | Yes |
| **Stale-connection recovery** | `RemoteProtocolError` (for example a dropped keep-alive connection) | No | Yes |
| **Backoff retries** (`RetryPolicy`, powered by [tenacity](https://tenacity.readthedocs.io/)) | Connection errors, timeouts, 429, 502, 503, 504 | Yes | **No**, opt-in (except when the server sends `Retry-After`) |

The rest of this page is mostly about the third layer. Backoff retries perform **no additional attempts unless you enable them**.

## Quick Start

Enable retries with a `RetryPolicy`:

```python
from folioclient import FolioClient, RetryPolicy

client = FolioClient(
    "https://folio.example.org",
    "tenant",
    "username",
    "password",
    retry_policy=RetryPolicy(max_retries=3),
)
```

or with an environment variable, read when the client is created:

```bash
export FOLIOCLIENT_MAX_SERVER_ERROR_RETRIES=3
python your_folio_script.py
```

An explicit `retry_policy=` always takes precedence over environment variables.

## What Is Retried

Backoff retries apply to `folio_get`, `folio_get_async`, `login` and `async_login`. They retry only failures that are likely to be transient:

- **Connection errors** and other network errors
- **Timeouts**
- **Remote protocol errors**
- **HTTP 429** (too many requests), 502 (bad gateway), 503 (service unavailable) and 504 (gateway timeout)

Other errors, such as 400, 401, 404 and 500, are raised immediately unless you change the status codes (see `status_codes` below). Writes (`folio_post`, `folio_put`, `folio_delete` and their async versions) do not get backoff retries unless you opt in per call with `idempotent=True` (see [Retrying writes](#retrying-writes)), because repeating them is not always safe. The one exception is a module sidecar's 503 that shows it never forwarded the request (see [When the server asks for a retry](#when-the-server-asks-for-a-retry)).

When retries are exhausted, the original FOLIO exception is raised (for example `FolioBadGatewayError`).

If the server sends a `Retry-After` header with any status in `status_codes` (by default 429, 502, 503 or 504), FolioClient waits at least that long, up to `max_wait`.

### When the server asks for a retry

A response that carries `Retry-After` (any status in `status_codes`, by default 429, 502, 503 or 504) is the server asking you to try again, for example while a module sidecar is still loading its entitlements or routes, or after it dropped a stale token. For long-running unattended jobs, waiting that out is better than failing, so these responses are retried **even when `max_retries` is `0`**, up to `retry_after_retries` times (default 5). The wait is the usual backoff or the requested time, whichever is longer, capped by `max_wait`. If `max_retries` is higher than `retry_after_retries`, the higher limit applies.

This applies only to statuses in `status_codes`, and, like all backoff retries, only to `folio_get`, `login` and writes called with `idempotent=True`. A 503 without a `Retry-After` header is not retried unless you set `max_retries` (the sidecar codes under **Writes** below are the one exception). Set `retry_after_retries=0` (or `FOLIOCLIENT_RETRY_AFTER_RETRIES=0`) to turn this off.

**Writes.** A `Retry-After` header alone does not make a write safe to repeat: it says when to try again, not that the server never processed the request. The exception is a 503 from a FOLIO module sidecar that says it stopped the request before forwarding it to the module. Its JSON body has an `errors[0].code` of `entitlements_not_loaded_error`, `routes_not_initialized_error` or `mod_users_keycloak_target_not_resolved_error`. `folio_post`, `folio_put` and `folio_delete` retry those up to `retry_after_retries` times **without** `idempotent=True`, because the module never saw the request. Any other 503 on a write, including the sidecar's `authorization_error` 503 (a module-to-module call that failed after the module had started), is retried only with `idempotent=True`.

## RetryPolicy

`RetryPolicy` is an immutable dataclass:

| Parameter | Default | Description |
|-----------|---------|-------------|
| `max_retries` | `0` | Retries after the first attempt (`0` = no retries) |
| `initial_delay` | `5.0` | Seconds to wait before the first retry |
| `factor` | `3.0` | Multiplier applied to the delay on each further retry |
| `max_wait` | `300.0` | Upper limit in seconds for any single wait, including `Retry-After` (`inf` for no limit) |
| `jitter` | `0.25` | Each wait is lengthened by a random 0 to 25% of itself so that clients which fail together do not retry together (`0` disables it) |
| `retry_after_retries` | `5` | Retries allowed when the server sends `Retry-After` with a retryable status. Applies even when `max_retries` is `0`; the larger limit wins (`0` turns it off) |
| `status_codes` | `{429, 502, 503, 504}` | HTTP statuses to retry. Connection errors and timeouts are always retried; an empty set retries only those. `401` and `403` are rejected because `FolioAuth` handles them |

Each `FolioClient` has its own policy, so two clients in one process can behave differently:

```python
from folioclient import FolioClient, RetryPolicy

patient = FolioClient(..., retry_policy=RetryPolicy(max_retries=5, initial_delay=10))
impatient = FolioClient(..., retry_policy=RetryPolicy(max_retries=1, initial_delay=1, jitter=0))
```

## Environment Variables

If you do not pass `retry_policy`, the policy is built from these variables **when the client is created**. Changing them afterwards does not affect an existing client.

| Variable | Default | Description |
|----------|---------|-------------|
| `FOLIOCLIENT_MAX_SERVER_ERROR_RETRIES` | `0` | Maximum number of retries (0 = no retries) |
| `FOLIOCLIENT_SERVER_ERROR_RETRY_DELAY` | `5.0` | Initial delay in seconds |
| `FOLIOCLIENT_SERVER_ERROR_RETRY_FACTOR` | `3.0` | Exponential backoff multiplier |
| `FOLIOCLIENT_SERVER_ERROR_MAX_WAIT` | `300` | Maximum single wait in seconds. `unlimited`, `inf` or `none` removes the limit |
| `FOLIOCLIENT_SERVER_ERROR_RETRY_JITTER` | `0.25` | Random extra wait as a fraction of each delay (`0` = none) |
| `FOLIOCLIENT_RETRY_AFTER_RETRIES` | `5` | Retries allowed when the server sends `Retry-After` with a retryable status, even if `max_retries` is 0 (`0` = off) |
| `FOLIOCLIENT_RETRY_STATUS_CODES` | `429,502,503,504` | Comma-separated HTTP statuses to retry. Set but empty = none (connection errors and timeouts only) |

:::{warning}
The `FOLIOCLIENT_*_AUTH_ERROR_*` variables and the un-prefixed `SERVER_ERROR_*` / `AUTH_ERROR_*` variables from FolioClient 1.x were removed in 2.0. They are ignored, and setting one emits a `DeprecationWarning`. See the [migration guide](migration.md).
:::

## Retry Timing

The wait before retry *n* is:

```
delay = initial_delay * factor ^ (n - 1)
delay = delay * (1 + random(0, jitter))
delay = max(delay, Retry-After)      # if the server sent one
wait  = min(delay, max_wait)
```

With the defaults and `max_retries=5` (jitter ignored for clarity):

| Retry | Calculation | Wait |
|-------|-------------|------|
| 1 | 5 * 3^0 | 5s |
| 2 | 5 * 3^1 | 15s |
| 3 | 5 * 3^2 | 45s |
| 4 | 5 * 3^3 | 135s |
| 5 | 5 * 3^4 = 405s | 300s (capped) |

## Configuration Examples

### Conservative (most production environments)

```python
RetryPolicy(max_retries=3, initial_delay=5, factor=3, max_wait=60)
# waits about 5s, 15s, 45s
```

### Aggressive (frequent transient issues, long-running scripts)

```python
RetryPolicy(max_retries=6, initial_delay=2, factor=2, max_wait=120)
# waits about 2s, 4s, 8s, 16s, 32s, 64s
```

### Development (fast feedback)

```python
RetryPolicy(max_retries=2, initial_delay=1, factor=2, max_wait=10, jitter=0)
```

## Authentication Flow Retries

These are always on and are not part of `RetryPolicy`. `FolioAuth` handles them inside the HTTP client, where it can see and replay the request itself.

- **401**: The token was rejected. FolioClient re-authenticates (unless another caller already refreshed it) and replays the request once, with no delay.
- **403**: Replayed once after a short delay.

| Variable | Default | Description |
|----------|---------|-------------|
| `FOLIOCLIENT_FORBIDDEN_RETRY_DELAY` | `1.0` | Seconds to wait before replaying a request that returned 403. `0` replays immediately. To turn the replay off, use `retry_forbidden=False` (see below) |

### Why a 403 is retried at all

In FOLIO Eureka, each module's sidecar authorizes a request by asking Keycloak for a permission decision. Before sidecar v4.1.0 (MODSIDECAR-192), any unexpected Keycloak response, such as a 5xx, was turned into a **403**. A failure to reach Keycloak at all (a timeout or connection error) still is. On those platform versions a 403 can be a *masked transient failure* of the authorization check (a timeout, a 502/503, a dropped connection) rather than a genuine permission denial. The authentication flow therefore replays a 403 once.

Because the condition has rarely cleared by the time an immediate replay reaches the server, the retry waits briefly first. The delay is deliberately short: a real permission denial cannot be distinguished from a masked transient today, so it pays the same cost.

```bash
# Wait longer, for environments with slower-recovering transient failures
export FOLIOCLIENT_FORBIDDEN_RETRY_DELAY=3.0

# Replay immediately, with no wait
export FOLIOCLIENT_FORBIDDEN_RETRY_DELAY=0
```

### Platforms that pass real errors through

Newer sidecars (v4.1.0 and later) pass an unexpected Keycloak status (usually a 5xx) through instead of masking it as a 403. On those versions a 403 usually means a genuine permission denial, so replaying it delays the error by the wait and sends one extra request. The exception is a failure to reach Keycloak at all (a timeout or connection error), which the sidecar still reports as a 403, and the response body is the same for both kinds. With `retry_forbidden=False` that transient case is no longer absorbed by the replay. Turn the replay off for a client with `retry_forbidden=False`:

```python
client = FolioClient(..., retry_forbidden=False)
```

This is a setting on each client, not an environment variable, so one process can talk to a platform that masks errors and one that does not. Only the 403 replay is affected; a 401 still refreshes the token and replays. `FOLIOCLIENT_FORBIDDEN_RETRY_DELAY=0` is not the same thing: it still replays, just without waiting.

The replay is on by default. Even on fixed sidecars a transient failure to reach Keycloak can still surface as a 403, and the response does not say which kind of 403 it is, so the replay is the cost of absorbing those. Turn it off only if you would rather see every 403 immediately.

:::{important}
On a platform that passes real errors through, transient backend failures now arrive as 502, 503 or 504 (or 500) rather than as a 403 that was replayed once. Nothing retries those unless you opt in: retries are off by default. If you relied on the single 403 replay to absorb transient failures, set `max_retries` (see [RetryPolicy](#retrypolicy)). A 500 is not retried unless you add it to `status_codes`.
:::

:::{note}
FolioClient 1.x could also retry a 403 several more times with exponential backoff and a fresh login (`FOLIOCLIENT_MAX_AUTH_ERROR_RETRIES`). That option was removed in 2.0. A 403 now gets a single replay.
:::

## Stale-Connection Recovery

If a request fails with `RemoteProtocolError` (typically a keep-alive connection that the server or a proxy has already closed), FolioClient retries the request once, immediately, on the same client. The connection pool discards the broken connection, so the retry opens a new one, and other requests sharing the client are not disturbed. If that also fails, the client is rebuilt (once, even if several threads or tasks fail together) and the request is tried a last time. The failed client is not closed straight away, because other calls may still be using it; it is closed when the `FolioClient` is closed. This happens regardless of `RetryPolicy`. If it still fails, `RemoteProtocolError` is treated like any other transient failure by the backoff layer.

Writes (`folio_post`, `folio_put`, `folio_delete` and their async versions) are replayed this way only with `idempotent=True`. A server can also drop a connection after it has received and processed a request, so repeating a write is not always safe.

## Monitoring Retries

Each backoff retry is logged at `INFO` on the `folioclient.retry` logger:

```python
import logging

logging.basicConfig(level=logging.INFO)

client = FolioClient(..., retry_policy=RetryPolicy(max_retries=3))
users = client.folio_get("/users", "users")
```

Example output:

```
INFO:folioclient.retry:Retrying FolioClient.folio_get in 5.7s (attempt 1) after FolioBadGatewayError: FOLIO bad gateway: Bad gateway - invalid response from FOLIO module
INFO:folioclient.retry:Retrying FolioClient.folio_get in 16.2s (attempt 2) after FolioBadGatewayError: FOLIO bad gateway: Bad gateway - invalid response from FOLIO module
```

For request-level detail (URLs and status codes), enable logging for `httpx2`.

## Best Practices

1. **Start conservative**: 2 to 3 retries with moderate delays.
2. **Keep the cap**: the default `max_wait=300` prevents very long hangs. Lower it if your scripts are interactive.
3. **Enable retries for long-running scripts**: migrations and bulk loads benefit the most from riding out a module restart.
4. **Consider downstream impact**: more retries means more load on a FOLIO system that may already be struggling.
5. **Remember timeouts multiply**: a call with a 60 second read timeout and `max_retries=3` can take several minutes to fail.

## Retrying writes

POST, PUT and DELETE are not retried by default: a timeout or 502/504 can mean FOLIO already processed the request, so repeating it may create a duplicate or fail on the second attempt (a DELETE, for example, can return 404 after the first one succeeded). If you know a particular call is safe to repeat, say so with `idempotent=True`:

```python
client.folio_put(f"/users/{user_id}", payload, idempotent=True)
client.folio_delete(f"/users/{user_id}", idempotent=True)
await client.folio_post_async("/users", payload, idempotent=True)  # only if your request is safe to repeat
```

The call is then retried with the client's `RetryPolicy`, exactly like `folio_get`, including `status_codes`. If `max_retries` is 0 (the default) the flag only matters for a response that sends `Retry-After` (see [When the server asks for a retry](#when-the-server-asks-for-a-retry)). The stale-connection replay (one immediate retry on `RemoteProtocolError`) also needs the flag for writes; see [Stale-Connection Recovery](#stale-connection-recovery).

## Custom Methods with Retry Protection

If you subclass `FolioClient` and add methods that call FOLIO directly (for example a PATCH endpoint, or when you want more control over the request), you can reuse the same decorators that protect the built-in methods.

```python
from folioclient import FolioClient
from folioclient.decorators import handle_remote_protocol_error, use_client_session
from folioclient.exceptions import folio_errors
from folioclient.retry import retry_transient


class MyFolioClient(FolioClient):
    @retry_transient
    @folio_errors
    @handle_remote_protocol_error
    @use_client_session
    def get_thing(self, thing_id):
        resp = self.httpx_client.get(f"things/{thing_id}")
        resp.raise_for_status()
        return resp.json()
```

- `@retry_transient` (from `folioclient.retry`) retries transient failures using the instance's `retry_policy`. It works on sync and async methods. Only use it on idempotent operations.
- `@retry_if_idempotent` (same module) does the same, but only for calls passed `idempotent=True`; the method must accept an `idempotent` keyword. This is what `folio_post`, `folio_put` and `folio_delete` use.
- `@folio_errors` translates `httpx2` exceptions into FOLIO exceptions. Put `@retry_transient` above it; retries recognize both forms.
- `@handle_remote_protocol_error` provides stale-connection recovery.
- `@use_client_session` provides the instance-level `httpx2.Client` or `AsyncClient`, creating a temporary one if needed.

:::{attention}
`handle_remote_protocol_error`, `use_client_session` and `use_client_session_with_generator` can only be applied to methods of `FolioClient` or a subclass, as they assume `self` is a `FolioClient`.
:::

**Handling partial success:** server errors can result in partial success (for example, a record created but the response lost). Prefer small, idempotent methods when retrying.

## Troubleshooting

**Retries not happening**
- Retries are off by default, apart from responses that send `Retry-After`. Set `max_retries` (or `FOLIOCLIENT_MAX_SERVER_ERROR_RETRIES`) above 0.
- Set environment variables *before* creating the client; they are read once.
- Confirm the error is one that is retried (see [What Is Retried](#what-is-retried)). A 500, for example, is not.
- Only `folio_get`, `folio_get_async` and login are retried automatically. Writes are retried only when called with `idempotent=True`.

**Retries taking too long**
- Lower `max_wait`, `factor` or `max_retries`.
- Check whether a `Retry-After` header is driving the wait; `max_wait` caps it.

**Too many retries**
- Reduce `max_retries`, and check for a systemic problem causing repeated failures.

**Requests that end in a 403 take about a second longer than expected**
- The authentication flow waits `FOLIOCLIENT_FORBIDDEN_RETRY_DELAY` (default `1.0s`) before replaying a 403, because FOLIO frequently reports masked transient failures as 403. If your platform passes real error statuses through (so a 403 is always a genuine denial), create the client with `retry_forbidden=False`.

**A DeprecationWarning mentions an environment variable**
- You have a retry variable from FolioClient 1.x set. It no longer does anything. See the [migration guide](migration.md).
