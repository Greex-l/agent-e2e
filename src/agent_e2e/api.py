"""Fixture pattern for scoped setup and verified cleanup, using the local shop."""

import json
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from http.client import HTTPConnection
from urllib.parse import urlsplit
from uuid import uuid4


def request(origin: str, method: str, path: str, body=None) -> int:
    target = urlsplit(origin)
    if target.hostname != "127.0.0.1" or target.scheme != "http" or not target.port:
        raise ValueError("Demo data setup is restricted to the loopback store")
    connection = HTTPConnection(target.hostname, target.port, timeout=5)
    try:
        connection.request(
            method, path, json.dumps(body) if body else None, {"Content-Type": "application/json"}
        )
        response = connection.getresponse()
        response.read()
        return response.status
    finally:
        connection.close()


@contextmanager
def seed_basket(origin: str, quantity: int, log: Callable[[dict], None]) -> Iterator[str]:
    """Know the resource key before sending the request, including on timeout."""
    key = uuid4().hex
    path = f"/api/baskets/{key}"
    cleanup = True
    try:
        status = request(origin, "PUT", path, {"quantity": quantity})
        # Never remove a pre-existing basket rejected by create.
        cleanup = status == 201 or status >= 500
        log({"kind": "setup", "resource": "basket", "status": status})
        if status != 201:
            raise RuntimeError(f"Basket setup failed ({status})")
        yield "/?basket=" + key
    finally:
        if cleanup:
            deleted = request(origin, "DELETE", path)
            absent = request(origin, "GET", path)
            log({"kind": "cleanup", "resource": "basket", "status": deleted, "verify": absent})
            if deleted not in (204, 404) or absent != 404:
                raise RuntimeError("Could not verify isolated basket cleanup")
