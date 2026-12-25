"""Small loopback shop with a scoped API for disposable test baskets."""

import json
import re
import time
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock, Thread
from urllib.parse import parse_qs, urlsplit

WEB = Path(__file__).with_name("web")
VARIANTS = ("base", "drift", "bug", "intermittent", "slow", "dropped", "pagination", "error500")
BASKET = re.compile(r"/api/baskets/[0-9a-f]{32}")
PRINTS = [
    {"id": f"P-{index:02d}", "title": f"Dune Light {index:02d}", "price": "$40.00"}
    for index in range(1, 7)
] + [
    {"id": f"P-{index:02d}", "title": f"Harbor Fog {index - 6:02d}", "price": "$48.00"}
    for index in range(7, 13)
]


@contextmanager
def storefront(variant: str = "base", port: int = 0) -> Iterator[str]:
    if variant not in VARIANTS:
        raise ValueError(f"Unknown storefront variant: {variant}")
    shop = (WEB / "shop.html").read_text(encoding="utf-8")
    baskets: dict[str, int] = {}
    lock = Lock()
    first_visit = True

    class Handler(BaseHTTPRequestHandler):
        def reply(self, status, data=b"", mime="application/json"):
            if not isinstance(data, bytes):
                data = json.dumps(data).encode()
            self.send_response(status)
            self.send_header("Content-Type", mime + "; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            nonlocal first_visit
            parsed = urlsplit(self.path)
            path = parsed.path
            if path == "/":
                selected = variant
                # Only the first unseeded page in this process has a renamed button.
                if selected == "intermittent":
                    with lock:
                        selected = "drift" if first_visit else "base"
                        if self.path == "/":
                            first_visit = False
                self.reply(200, shop.replace("{{variant}}", selected).encode(), "text/html")
            elif path == "/search":
                if variant == "error500":
                    self.close_connection = True
                    return
                page = (WEB / "search.html").read_text(encoding="utf-8")
                self.reply(200, page.encode(), "text/html")
            elif path == "/catalog":
                self.reply(200, {"unit": 4000, "percent": 10})
            elif path == "/api/prints":
                if variant == "error500":
                    return self.reply(500, {"error": "Service unavailable"})
                if variant == "dropped":
                    self.close_connection = True
                    return
                if variant == "slow":
                    time.sleep(2.2)
                query = parse_qs(parsed.query)
                text = (query.get("q", [""])[0] or "").strip().lower()
                try:
                    requested = max(1, int(query.get("page", ["1"])[0]))
                except ValueError:
                    return self.reply(400)
                filtered = [row for row in PRINTS if not text or text in row["title"].lower()]
                per_page = 6
                pages = max(1, (len(filtered) + per_page - 1) // per_page)
                page = min(requested, pages)
                if variant == "pagination" and page == 2:
                    rows = filtered[:per_page]
                else:
                    start = (page - 1) * per_page
                    rows = filtered[start : start + per_page]
                self.reply(
                    200, {"page": requested, "pages": pages, "total": len(filtered), "rows": rows}
                )
            elif BASKET.fullmatch(path):
                with lock:
                    quantity = baskets.get(path)
                self.reply(200, {"quantity": quantity}) if quantity else self.reply(404)
            elif path == "/favicon.ico":
                self.reply(204)
            else:
                self.reply(404)

        def do_PUT(self):
            if not BASKET.fullmatch(self.path):
                return self.reply(404)
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 256:
                    return self.reply(400)
                qty = json.loads(self.rfile.read(size))["quantity"]
                if type(qty) is not int or not 1 <= qty <= 50:
                    return self.reply(422)
            except (ValueError, KeyError, TypeError):
                return self.reply(400)
            with lock:
                if self.path in baskets:
                    return self.reply(409)
                baskets[self.path] = qty
            self.reply(201, {"quantity": qty})

        def do_DELETE(self):
            if not BASKET.fullmatch(self.path):
                return self.reply(404)
            with lock:
                removed = baskets.pop(self.path, None)
            self.reply(204 if removed else 404)

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", port), Handler) as server:
        worker = Thread(target=server.serve_forever, args=(0.08,), daemon=True)
        worker.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            worker.join()
