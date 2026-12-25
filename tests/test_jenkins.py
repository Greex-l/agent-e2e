import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from urllib.parse import parse_qs
from uuid import uuid4

import pytest

from agent_e2e.cli import parse_args
from agent_e2e.jenkins import Jenkins, evaluate

RUN = {
    "schema": 1,
    "total": 12,
    "goal": 3,
    "streak": 3,
    "waves": 4,
    "created": 45,
    "cleaned": 45,
    "issues": 1,
    "repaired": 1,
    "unstable": 1,
    "status": "verified",
    "final": {"passed": 12},
    "variant": "intermittent",
    "workers": 3,
    "proposer": "reference",
}


def test_follow_exact_queued_build_and_summary():
    paths = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            paths.append(self.path)
            assert self.headers["Authorization"].startswith("Basic ")
            body = parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode())
            assert body["VARIANT"] == ["intermittent"] and body["SHARDS"] == ["6"]
            self.send_response(201)
            self.send_header("Location", "https://untrusted.invalid/ci/queue/item/79/")
            self.end_headers()

        def do_GET(self):
            path = self.path.split("?")[0]
            paths.append(path)
            if path == "/ci/queue/item/79/api/json":
                payload = {
                    "cancelled": False,
                    "executable": {"number": 15} if paths.count(path) > 1 else None,
                }
            elif path.endswith("/15/api/json"):
                payload = {"number": 15, "building": paths.count(path) == 1, "result": "SUCCESS"}
            elif path.endswith("/15/artifact/ci-summary.json"):
                payload = RUN
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps(payload).encode())

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        try:
            client = Jenkins(
                f"http://127.0.0.1:{server.server_port}/ci", "local", uuid4().hex, "group/shop"
            )
            assert client.follow(interval=0, deadline=3)["ok"]
            assert paths == ["/ci/job/group/job/shop/buildWithParameters"] + [
                "/ci/queue/item/79/api/json"
            ] * 2 + ["/ci/job/group/job/shop/15/api/json"] * 2 + [
                "/ci/job/group/job/shop/15/artifact/ci-summary.json"
            ]
            paths.clear()
            assert client.follow(build=15, interval=0, deadline=3)["ok"]
            assert len(paths) == 3 and all("/15/" in path for path in paths)
        finally:
            server.shutdown()
            thread.join()


@pytest.mark.parametrize(
    "change",
    [
        {"status": "blocked"},
        {"streak": 2},
        {"cleaned": 44},
        {"repaired": 0},
        {"final": {"passed": 11}},
        {"total": 0},
    ],
)
def test_false_green(change):
    assert not evaluate(15, "SUCCESS", {**RUN, **change})["ok"]
    assert not evaluate(15, "FAILURE", RUN)["ok"]


def test_invalid_or_cancelled_build(monkeypatch):
    with pytest.raises(SystemExit):
        parse_args(["jenkins", "--job", "group/shop"])
    with pytest.raises(ValueError):
        Jenkins("http://example.invalid", "local", uuid4().hex, "shop")
    with pytest.raises(ValueError):
        evaluate(10, "SUCCESS", {})
    client = Jenkins("https://example.invalid", "local", uuid4().hex, "shop")
    replies = iter([79, {"cancelled": True}, {"number": 16}])
    monkeypatch.setattr(client, "call", lambda *a, **kw: next(replies))
    with pytest.raises(ValueError, match="cancelled"):
        client.follow()
    with pytest.raises(ValueError, match="identity"):
        client.follow(build=15)
    with pytest.raises(TimeoutError):
        client.follow(build=15, deadline=0)
