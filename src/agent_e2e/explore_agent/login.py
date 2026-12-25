"""Deterministic bilingual login ladder, terms confirmation and SSO settling."""

import re
import time
from dataclasses import dataclass, field

POLL_INTERVAL_S = 0.15
SSO_POLL_TIMES = 20
LOGIN_PAGE_POLL_TIMES = 8

USERNAME_TARGETS = [
    "getByRole('textbox', { name: '用户名' })",
    "getByRole('textbox', { name: 'Username' })",
    "getByRole('textbox', { name: '邮箱' })",
    "getByRole('textbox', { name: 'Email' })",
]
PASSWORD_TARGETS = [
    "getByRole('textbox', { name: '密码' })",
    "getByRole('textbox', { name: 'Password' })",
]
SUBMIT_TARGETS = [
    "getByRole('button', { name: '登录' })",
    "getByRole('button', { name: 'Sign in' })",
    "getByRole('button', { name: 'Log in' })",
    "getByRole('button', { name: 'Login' })",
]
CONTINUE_TARGETS = [
    "getByRole('button', { name: '继续' })",
    "getByRole('button', { name: 'Continue' })",
]
TERMS_KEYWORDS = re.compile(r"条款|隐私|terms|privacy", re.I)
LOGIN_PAGE_HINT = re.compile(r'textbox "用户名"|textbox "密码"|"Username"|"Password"', re.I)


@dataclass
class LoginResult:
    ok: bool = False
    fallback_needed: bool = False
    note: str = ""
    events: list[str] = field(default_factory=list)


def _try_ladder(pw, fn, targets: list[str], arg: str | None = None):
    for target in targets:
        result = fn(target, arg) if arg is not None else fn(target)
        if result.ok:
            return result
    return None


def _page_text(pw) -> tuple[str, object]:
    result = pw.snapshot()
    text = ""
    snapshot = getattr(result, "snapshot_path", None)
    if snapshot is not None and snapshot.exists():
        try:
            text = snapshot.read_text(encoding="utf-8", errors="replace")
        except OSError:
            text = ""
    return text, result


def is_login_page(text: str) -> bool:
    return bool(LOGIN_PAGE_HINT.search(text)) and bool(
        re.search(r"登录|Sign in|Log in", text, re.I)
    )


def _append_blocks(archive, blocks, secrets):
    if archive is not None and blocks:
        archive.append_blocks(blocks, secrets=secrets)


def _perform_login(
    pw,
    username: str,
    password: str,
    archive,
    events: list[str],
    poll_interval: float = POLL_INTERVAL_S,
) -> bool:
    secrets = [value for value in (username, password) if value]
    result = _try_ladder(
        pw, lambda target, value: pw.fill(target, value), USERNAME_TARGETS, username
    )
    if result is None:
        events.append("username selector ladder exhausted")
        return False
    _append_blocks(archive, result.blocks, secrets)
    result = _try_ladder(
        pw, lambda target, value: pw.fill(target, value), PASSWORD_TARGETS, password
    )
    if result is None:
        events.append("password selector ladder exhausted")
        return False
    _append_blocks(archive, result.blocks, secrets)
    result = _try_ladder(pw, lambda target: pw.click(target), SUBMIT_TARGETS)
    if result is None:
        events.append("submit button selector ladder exhausted")
        return False
    _append_blocks(archive, result.blocks, secrets)
    time.sleep(poll_interval)
    if not _handle_terms(pw, archive, events, secrets, poll_interval):
        return False
    return _wait_sso_settled(pw, events, poll_interval)


def _handle_terms(
    pw,
    archive,
    events: list[str],
    secrets: list[str],
    poll_interval: float,
    max_rounds: int = 3,
) -> bool:
    for _ in range(max_rounds):
        text, _result = _page_text(pw)
        if not TERMS_KEYWORDS.search(text):
            return True
        result = _try_ladder(pw, lambda target: pw.check(target), ["getByRole('checkbox')"])
        if result is None:
            events.append("terms checkbox not found")
        else:
            _append_blocks(archive, result.blocks, secrets)
        result = _try_ladder(pw, lambda target: pw.click(target), CONTINUE_TARGETS)
        if result is None:
            events.append("terms continue button not found")
            return False
        _append_blocks(archive, result.blocks, secrets)
        time.sleep(poll_interval)
    events.append("terms confirmation did not clear")
    return False


def _wait_sso_settled(pw, events: list[str], poll_interval: float) -> bool:
    left_auth = False
    last_url: str | None = None
    stable = 0
    content_ok = False
    for _ in range(SSO_POLL_TIMES + 5):
        text, result = _page_text(pw)
        url = getattr(result, "page_url", None)
        if url and "/auth/" not in url:
            left_auth = True
            if text.strip():
                content_ok = True
                if url == last_url:
                    stable += 1
                    if stable >= 1:
                        return True
                else:
                    stable = 0
            last_url = url
        time.sleep(poll_interval)
    if not left_auth:
        events.append("SSO redirect did not leave /auth/")
    elif not content_ok:
        events.append("SSO landing page did not render content")
    else:
        events.append("SSO redirect URL did not settle")
    return False


def recover_sso(
    pw,
    username: str,
    password: str,
    archive,
    intended_url: str | None = None,
    poll_interval: float = POLL_INTERVAL_S,
) -> bool:
    """Recover after a direct goto bounced back to the SSO login page."""
    events: list[str] = []
    if not _perform_login(pw, username, password, archive, events, poll_interval):
        return False
    if intended_url:
        result = pw.goto(intended_url)
        if archive is not None and result.ok:
            archive.append_blocks(result.blocks, secrets=[v for v in (username, password) if v])
        return result.ok and result.page_url is not None and "/auth/" not in (result.page_url or "")
    return True


def deterministic_login(
    pw,
    portal_url: str,
    username: str,
    password: str,
    archive=None,
    poll_interval: float = POLL_INTERVAL_S,
) -> LoginResult:
    result = LoginResult()
    events = result.events
    if archive is not None:
        archive.append_section("Login")
    opened = pw.open(portal_url)
    if archive is not None and opened.ok:
        archive.append_blocks(opened.blocks)
    if not opened.ok:
        result.fallback_needed = True
        result.note = f"open failed: {opened.error}"
        return result
    saw_login_page = False
    for _ in range(LOGIN_PAGE_POLL_TIMES):
        text, _snapshot = _page_text(pw)
        if text and is_login_page(text):
            saw_login_page = True
            break
        time.sleep(poll_interval)
    if not saw_login_page:
        _text, current = _page_text(pw)
        url = getattr(current, "page_url", None)
        if url and "/auth/" not in url:
            result.ok = True
            result.note = "open left /auth/; already signed in"
            return result
        result.fallback_needed = True
        result.note = "login page did not appear and /auth/ was not left"
        return result
    if not _perform_login(pw, username, password, archive, events, poll_interval):
        result.fallback_needed = True
        result.note = "deterministic login failed: " + "; ".join(events)
        return result
    result.ok = True
    result.note = "deterministic login succeeded"
    return result
