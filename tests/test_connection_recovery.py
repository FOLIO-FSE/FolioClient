"""Dropped-connection recovery against a real local TCP server.

The server drops a request without replying, which is what a server or proxy closing a
pooled keep-alive connection looks like to the client (``RemoteProtocolError``). These tests
use real sockets, so they exercise httpx2/httpcore connection handling, not mocks.
"""

import asyncio
import json
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from folioclient import FolioClient, RetryPolicy
from folioclient.exceptions import FolioProtocolError

LOGIN = {
    "accessTokenExpiration": "2099-01-01T00:00:00Z",
    "refreshTokenExpiration": "2099-01-01T00:00:00Z",
}


class Server:
    def __init__(self):
        self.drops = 0  # how many /thing requests to drop without replying
        self.seen = {"GET": 0, "POST": 0}
        self.url = ""
        self._lock = threading.Lock()

    def reset(self, drops):
        with self._lock:
            self.drops = drops
            self.seen = {"GET": 0, "POST": 0}

    def _should_drop(self, method):
        with self._lock:
            self.seen[method] = self.seen.get(method, 0) + 1
            if self.drops > 0:
                self.drops -= 1
                return True
            return False

    async def handle(self, reader, writer):
        try:
            while True:
                line = await reader.readline()
                if not line:
                    break
                method, path = line.split()[0].decode(), line.split()[1].decode()
                length = 0
                while (header := await reader.readline()) not in (b"\r\n", b""):
                    if header.lower().startswith(b"content-length"):
                        length = int(header.split(b":")[1])
                if length:
                    await reader.readexactly(length)
                if "login-with-expiry" in path:
                    body = json.dumps(LOGIN).encode()
                    head = (
                        b"HTTP/1.1 201 Created\r\nContent-Type: application/json\r\n"
                        b"Set-Cookie: folioAccessToken=a; Path=/\r\n"
                        b"Set-Cookie: folioRefreshToken=r; Path=/\r\n"
                    )
                elif path.startswith("/thing"):
                    if self._should_drop(method):
                        await asyncio.sleep(0.05)  # let concurrent requests overlap
                        writer.close()
                        return
                    await asyncio.sleep(0.2)
                    body = json.dumps({"ok": True}).encode()
                    head = b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
                else:
                    body = b"{}"
                    head = b"HTTP/1.1 404 Not Found\r\nContent-Type: application/json\r\n"
                writer.write(head + b"Content-Length: %d\r\n\r\n" % len(body) + body)
                await writer.drain()
        except (ConnectionError, asyncio.IncompleteReadError):
            pass
        finally:
            writer.close()


@pytest.fixture(scope="module")
def server():
    srv = Server()
    ready = threading.Event()

    def run():
        async def main():
            tcp = await asyncio.start_server(srv.handle, "127.0.0.1", 0)
            srv.url = f"http://127.0.0.1:{tcp.sockets[0].getsockname()[1]}"
            ready.set()
            async with tcp:
                await tcp.serve_forever()

        asyncio.run(main())

    threading.Thread(target=run, daemon=True).start()
    assert ready.wait(10)
    return srv


@pytest.fixture(autouse=True)
def _no_retry_policy_env(monkeypatch):
    import os

    for key in list(os.environ):
        if key.startswith("FOLIOCLIENT_"):
            monkeypatch.delenv(key)


def _client(server):
    return FolioClient(
        server.url, "diku", "u", "p", ssl_verify=False, retry_policy=RetryPolicy(max_retries=0)
    )


def test_threads_sharing_a_client_all_survive_a_dropped_connection(server):
    server.reset(drops=1)
    with _client(server) as client, ThreadPoolExecutor(8) as pool:
        results = list(pool.map(lambda _: client.folio_get("/thing"), range(8)))
    assert results == [{"ok": True}] * 8


@pytest.mark.asyncio
async def test_tasks_sharing_a_client_all_survive_a_dropped_connection(server):
    server.reset(drops=1)
    async with _client(server) as client:
        results = await asyncio.gather(*(client.folio_get_async("/thing") for _ in range(8)))
    assert results == [{"ok": True}] * 8


def test_a_client_without_a_context_manager_is_usable_across_event_loops(server):
    """A rebuilt client must not outlive the call and stay bound to a closed loop."""
    client = _client(server)

    async def get():
        return await client.folio_get_async("/thing")

    server.reset(drops=1)
    assert asyncio.run(get()) == {"ok": True}
    server.reset(drops=0)
    assert asyncio.run(get()) == {"ok": True}


def test_two_consecutive_drops_rebuild_the_client_and_still_succeed(server):
    server.reset(drops=2)
    with _client(server) as client:
        first = client.httpx_client
        assert client.folio_get("/thing") == {"ok": True}
        assert client.httpx_client is not first


def test_a_write_is_not_replayed_after_a_dropped_connection(server):
    server.reset(drops=1)
    with _client(server) as client:
        with pytest.raises(FolioProtocolError):
            client.folio_post("/thing", {"a": 1})
    assert server.seen["POST"] == 1


def test_an_idempotent_write_is_replayed_after_a_dropped_connection(server):
    server.reset(drops=1)
    with _client(server) as client:
        assert client.folio_post("/thing", {"a": 1}, idempotent=True) == {"ok": True}
    assert server.seen["POST"] == 2
