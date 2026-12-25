"""Synthetic loopback portal with bilingual login, terms, tenant profile and token fallback.

Accounts and tokens are generated per process and stay in memory. Nothing here
writes credentials to disk, traces, reports or command output.
"""

import html
import json
import re
import secrets
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Lock, Thread
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

PROFILES = {
    "studio": ("studio", "Fieldwork Studio"),
    "gallery": ("gallery", "Fieldwork Gallery"),
}
FEATURE_PROFILES = {
    "studio": "studio",
    "orders": "studio",
    "prints": "studio",
    "gallery": "gallery",
}


@dataclass(frozen=True)
class Profile:
    name: str
    env: str
    tenant: str
    job: int | None
    label: str


def resolve_profile(hint: str | None, feature: str) -> Profile:
    """Resolve ``<env>/<feature>_jobN`` style hints to a synthetic tenant profile."""
    raw = (hint or "").strip()
    env = "local"
    if "/" in raw:
        env, raw = raw.split("/", 1)
        env = env.strip() or "local"
    name = raw
    job = None
    match = re.fullmatch(r"(.+?)_job(\d+)", name)
    if match:
        name, job = match.group(1), int(match.group(2))
    if not name:
        derived = feature.strip()
        feature_job = re.fullmatch(r"(.+?)_job(\d+)", derived)
        if feature_job:
            derived, job = feature_job.group(1), int(feature_job.group(2))
        name = FEATURE_PROFILES.get(derived, "")
    if name not in PROFILES:
        raise ValueError(f"Unknown portal profile: {hint or feature!r}")
    tenant, label = PROFILES[name]
    full = f"{env}/{name}" + (f"_job{job}" if job is not None else "")
    return Profile(full, env, tenant, job, label)


def _loopback(origin: str):
    target = urlsplit(origin)
    if target.scheme != "http" or target.hostname != "127.0.0.1" or not target.port:
        raise ValueError("Portal demo is restricted to the loopback server")
    return target.hostname, target.port


def _html_page(title: str, body: str) -> bytes:
    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>{html.escape(title)}</title>"
        "<style>body{font:16px/1.5 system-ui;margin:6vh auto;width:min(90%,720px);"
        "background:#f6f5ef;color:#1f302b}label{display:block;margin:14px 0 4px}"
        "input[type=text],input[type=password]{padding:10px;width:100%;box-sizing:border-box}"
        "button{margin-top:16px;padding:10px 18px;cursor:pointer}"
        "main{background:#fff;padding:28px;border-radius:12px}</style></head><body>"
        f"<main><h1>{html.escape(title)}</h1>{body}</main></body></html>"
    ).encode()


class Portal:
    def __init__(
        self,
        origin: str,
        profile: Profile,
        username: str,
        secret: str,
        refresh: str,
    ):
        self.origin = origin
        self.profile = profile
        self.tenant = profile.tenant
        self._username = username
        self._secret = secret
        self._refresh = refresh

    @property
    def account(self) -> tuple[str, str]:
        return self._username, self._secret

    def client(self) -> "PortalClient":
        return PortalClient(self.origin, self.tenant, self._refresh)


class PortalClient:
    """Tiny API client that falls back to a secondary token issuer."""

    def __init__(self, origin: str, tenant: str, refresh: str):
        self.origin = origin.rstrip("/")
        self.tenant = tenant
        self._refresh = refresh
        self._token: str | None = None
        self.used_fallback = False

    def _request(self, method: str, path: str, body=None, token: str | None = None):
        host, port = _loopback(self.origin)
        connection = HTTPConnection(host, port, timeout=5)
        try:
            headers = {"Content-Type": "application/json"}
            if token:
                headers["Authorization"] = "Bearer " + token
            connection.request(
                method, path, json.dumps(body) if body is not None else None, headers
            )
            response = connection.getresponse()
            raw = response.read(200_000)
            try:
                data = json.loads(raw) if raw else {}
            except json.JSONDecodeError:
                data = {}
            return response.status, data
        finally:
            connection.close()

    def token(self) -> str:
        if self._token:
            return self._token
        status, data = self._request("POST", "/api/auth/token", {"refresh": self._refresh})
        if status == 503:
            self.used_fallback = True
            status, data = self._request(
                "POST", "/api/auth/token/fallback", {"refresh": self._refresh}
            )
        if status != 200 or not isinstance(data, dict) or not isinstance(data.get("token"), str):
            raise RuntimeError(f"Portal token request failed ({status})")
        self._token = data["token"]
        return self._token

    def create_draft(self, title: str):
        return self._request(
            "POST", f"/api/{self.tenant}/drafts", {"title": title}, token=self.token()
        )

    def get_draft(self, draft_id: str):
        return self._request("GET", f"/api/{self.tenant}/drafts/{draft_id}", token=self.token())

    def delete_draft(self, draft_id: str):
        return self._request("DELETE", f"/api/{self.tenant}/drafts/{draft_id}", token=self.token())


class PortalDataFactory:
    """Owned synthetic data setup and verified cleanup over the portal API."""

    def __init__(self, client: PortalClient):
        self.client = client
        self.events: list[dict] = []

    def create(self, **fields) -> str:
        title = str(fields.get("title", "Synthetic draft")).strip()[:120]
        if not title:
            raise ValueError("Draft title must be non-empty")
        status, data = self.client.create_draft(title)
        self.events.append({"kind": "setup", "resource": "draft", "status": status})
        if status != 201 or not isinstance(data, dict) or not data.get("id"):
            raise RuntimeError(f"Draft setup failed ({status})")
        return str(data["id"])

    def cleanup(self, resource_id: str) -> bool:
        status, _ = self.client.delete_draft(resource_id)
        absent, _ = self.client.get_draft(resource_id)
        self.events.append(
            {"kind": "cleanup", "resource": "draft", "status": status, "verify": absent}
        )
        return status in (204, 404) and absent == 404

    @contextmanager
    def owned(self, title: str = "Synthetic draft") -> Iterator[str]:
        resource = None
        created = False
        try:
            resource = self.create(title=title)
            created = True
            yield resource
        finally:
            if created and resource is not None and not self.cleanup(resource):
                raise RuntimeError("Could not verify isolated draft cleanup")


@contextmanager
def portal(
    profile: str = "studio",
    port: int = 0,
    *,
    primary_token: bool = True,
) -> Iterator[Portal]:
    """Serve a synthetic portal on loopback with per-process credentials."""
    resolved = resolve_profile(profile, profile)
    tenant, label = resolved.tenant, resolved.label
    username = "synthetic-" + secrets.token_hex(3)
    secret = secrets.token_urlsafe(12)
    api_token = secrets.token_hex(16)
    refresh = secrets.token_hex(12)
    terms_seen: set[str] = set()
    sessions: dict[str, str] = {}
    codes: dict[str, str] = {}
    drafts: dict[str, dict[str, dict[str, str]]] = {}
    lock = Lock()

    def issue_code() -> str:
        code = secrets.token_hex(8)
        with lock:
            codes[code] = tenant
        return code

    class Handler(BaseHTTPRequestHandler):
        def reply(self, status, data=b"", mime="application/json", headers=None):
            if not isinstance(data, bytes):
                data = json.dumps(data).encode()
            self.send_response(status)
            self.send_header("Content-Type", mime + "; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(data)))
            for key, value in (headers or {}).items():
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(data)

        def redirect(self, location, headers=None):
            self.send_response(302)
            self.send_header("Location", location)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", "0")
            for key, value in (headers or {}).items():
                self.send_header(key, value)
            self.end_headers()

        def session_tenant(self):
            cookie = self.headers.get("Cookie", "")
            for part in cookie.split(";"):
                name, _, value = part.strip().partition("=")
                if name == "ae_portal":
                    with lock:
                        return sessions.get(value)
            return None

        def read_body(self, limit=8192):
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= limit:
                return None
            return self.rfile.read(size)

        def do_GET(self):
            parsed = urlsplit(self.path)
            path = parsed.path
            query = parse_qs(parsed.query)
            if path == "/favicon.ico":
                return self.reply(204)
            if path == "/":
                if self.session_tenant() == tenant:
                    return self.redirect(f"/portal/{tenant}/studio")
                return self.redirect("/auth/login?next=" + f"/portal/{tenant}/studio")
            if path == "/auth/login":
                next_url = html.escape(query.get("next", [f"/portal/{tenant}/studio"])[0])
                body = (
                    f"<p>Tenant: {html.escape(label)}</p>"
                    '<form method="post" action="/auth/session">'
                    f'<input type="hidden" name="next" value="{next_url}">'
                    '<label for="username">用户名 / Username</label>'
                    '<input id="username" name="username" type="text" aria-label="用户名" '
                    'autocomplete="off" required>'
                    '<label for="password">密码 / Password</label>'
                    '<input id="password" name="password" type="password" aria-label="密码" required>'
                    '<button type="submit">登录 / Sign in</button></form>'
                )
                return self.reply(200, _html_page("Fieldwork portal", body), "text/html")
            if path == "/auth/terms":
                next_url = html.escape(query.get("next", [f"/portal/{tenant}/studio"])[0])
                body = (
                    "<p>条款 / Terms and 隐私 / Privacy notice for this synthetic portal.</p>"
                    '<form method="post" action="/auth/terms">'
                    f'<input type="hidden" name="next" value="{next_url}">'
                    '<label><input type="checkbox" name="accept" aria-label="同意条款 / Accept terms">'
                    " 同意条款 / Accept terms</label>"
                    '<button type="submit">继续 / Continue</button></form>'
                )
                return self.reply(200, _html_page("Terms confirmation", body), "text/html")
            if path == "/auth/authorize":
                code = query.get("code", [""])[0]
                with lock:
                    valid = codes.get(code) == tenant
                if not valid:
                    return self.reply(
                        400, _html_page("Authorization", "<p>Invalid code</p>"), "text/html"
                    )
                next_url = query.get("next", [f"/portal/{tenant}/studio"])[0]
                return self.redirect(f"/auth/callback?code={code}&next={html.escape(next_url)}")
            if path == "/auth/callback":
                code = query.get("code", [""])[0]
                with lock:
                    valid = codes.pop(code, None) == tenant
                if not valid:
                    return self.reply(
                        400, _html_page("Authorization", "<p>Invalid code</p>"), "text/html"
                    )
                session = secrets.token_hex(12)
                with lock:
                    sessions[session] = tenant
                next_url = query.get("next", [f"/portal/{tenant}/studio"])[0]
                if not next_url.startswith("/") or next_url.startswith("//"):
                    next_url = f"/portal/{tenant}/studio"
                return self.redirect(
                    next_url,
                    headers={"Set-Cookie": f"ae_portal={session}; Path=/; HttpOnly; SameSite=Lax"},
                )
            if path == f"/portal/{tenant}/studio":
                if self.session_tenant() != tenant:
                    if self.session_tenant():
                        return self.reply(
                            403,
                            _html_page("Tenant mismatch", "<p>Forbidden tenant</p>"),
                            "text/html",
                        )
                    return self.redirect("/auth/login?next=" + f"/portal/{tenant}/studio")
                body = (
                    f"<p>Tenant: {html.escape(tenant)} · {html.escape(label)}</p>"
                    "<section><h2>Draft orders</h2>"
                    '<p id="empty">No drafts yet.</p><ul id="drafts"></ul>'
                    '<button data-testid="create-draft">Create draft</button>'
                    '<p role="status" id="status"></p></section>'
                    "<script>let count=0;"
                    "const list=document.getElementById('drafts');"
                    "document.querySelector('[data-testid=create-draft]').addEventListener('click',()=>{"
                    "count+=1;document.getElementById('empty').hidden=true;"
                    "const item=document.createElement('li');"
                    "item.textContent='Draft order #'+count;list.appendChild(item);"
                    "document.getElementById('status').textContent='Draft #'+count+' created';});</script>"
                )
                return self.reply(200, _html_page("Studio workspace", body), "text/html")
            if path == "/api/auth/token":
                if not primary_token:
                    return self.reply(503, {"error": "primary issuer unavailable"})
                return self.reply(200, {"token": api_token, "tenant": tenant, "source": "primary"})
            if path.startswith("/api/") and path.endswith("/drafts"):
                return self.drafts_collection(path)
            if path.startswith("/api/") and "/drafts/" in path:
                return self.draft_item(path)
            return self.reply(404)

        def do_POST(self):
            parsed = urlsplit(self.path)
            path = parsed.path
            raw = self.read_body()
            if raw is None:
                return self.reply(400)
            if path == "/auth/session":
                form = parse_qs(raw.decode("utf-8", "replace"))
                user = form.get("username", [""])[0]
                supplied = form.get("password", [""])[0]
                next_url = form.get("next", [f"/portal/{tenant}/studio"])[0]
                if user != username or not secrets.compare_digest(supplied, secret):
                    return self.reply(401, _html_page("Login", "<p>Invalid login</p>"), "text/html")
                with lock:
                    accepted = tenant in terms_seen
                if not accepted:
                    return self.redirect(f"/auth/terms?next={html.escape(next_url)}")
                return self.redirect(
                    f"/auth/authorize?code={issue_code()}&next={html.escape(next_url)}"
                )
            if path == "/auth/terms":
                form = parse_qs(raw.decode("utf-8", "replace"))
                next_url = form.get("next", [f"/portal/{tenant}/studio"])[0]
                with lock:
                    terms_seen.add(tenant)
                return self.redirect(
                    f"/auth/authorize?code={issue_code()}&next={html.escape(next_url)}"
                )
            if path == "/api/auth/token":
                if not primary_token:
                    return self.reply(503, {"error": "primary issuer unavailable"})
                return self.reply(200, {"token": api_token, "tenant": tenant, "source": "primary"})
            if path == "/api/auth/token/fallback":
                try:
                    body = json.loads(raw)
                except json.JSONDecodeError:
                    return self.reply(400)
                if not isinstance(body, dict) or body.get("refresh") != refresh:
                    return self.reply(401)
                return self.reply(200, {"token": api_token, "tenant": tenant, "source": "fallback"})
            if path.startswith("/api/") and path.endswith("/drafts"):
                return self.drafts_collection(path, raw)
            return self.reply(404)

        def do_DELETE(self):
            path = urlsplit(self.path).path
            if path.startswith("/api/") and "/drafts/" in path:
                return self.draft_item(path)
            return self.reply(404)

        def authorized(self):
            header = self.headers.get("Authorization", "")
            return header == "Bearer " + api_token

        def drafts_collection(self, path, raw=None):
            parts = path.strip("/").split("/")
            if len(parts) != 3 or parts[1] != tenant:
                return self.reply(403 if parts[0] == "api" else 404)
            if not self.authorized():
                return self.reply(401)
            if raw is None:
                return self.reply(405)
            try:
                body = json.loads(raw)
                title = str(body.get("title", "")).strip()[:120]
            except (json.JSONDecodeError, AttributeError):
                return self.reply(400)
            if not title:
                return self.reply(422)
            draft_id = uuid4().hex
            with lock:
                drafts.setdefault(tenant, {})[draft_id] = {"id": draft_id, "title": title}
            return self.reply(201, {"id": draft_id, "title": title, "tenant": tenant})

        def draft_item(self, path):
            parts = path.strip("/").split("/")
            if len(parts) != 4 or parts[1] != tenant:
                return self.reply(403 if len(parts) > 1 and parts[1] != tenant else 404)
            if not self.authorized():
                return self.reply(401)
            draft_id = parts[3]
            with lock:
                if self.command == "DELETE":
                    removed = drafts.get(tenant, {}).pop(draft_id, None)
                    return self.reply(204 if removed else 404)
                item = drafts.get(tenant, {}).get(draft_id)
            return self.reply(200, item) if item else self.reply(404)

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", port), Handler) as server:
        worker = Thread(target=server.serve_forever, args=(0.05,), daemon=True)
        worker.start()
        try:
            yield Portal(
                f"http://127.0.0.1:{server.server_port}", resolved, username, secret, refresh
            )
        finally:
            server.shutdown()
            worker.join()
