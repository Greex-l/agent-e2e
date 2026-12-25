"""In-process Playwright adapter for offline loopback exploration demos."""

import json
import re
import time
from pathlib import Path

from playwright.sync_api import Error, sync_playwright

from .digest import INTERACTIVE_ROLES
from .pw_cli import CommandResult

SNAPSHOT_JS = r"""() => {
  const interactiveRoles = new Set(['link','button','textbox','checkbox','radio','combobox',
    'searchbox','menuitem','tab','treeitem','switch','slider','option']);
  const structural = new Set(['heading','paragraph']);
  function nameOf(el, role) {
    const aria = el.getAttribute('aria-label');
    if (aria) return aria.trim();
    const labelledby = el.getAttribute('aria-labelledby');
    if (labelledby) {
      const label = document.getElementById(labelledby);
      if (label) return label.innerText.replace(/\s+/g, ' ').trim();
    }
    if (el.matches('input,textarea,select')) {
      const placeholder = el.getAttribute('placeholder');
      if (placeholder) return placeholder.trim();
      if (el.id) {
        const label = document.querySelector('label[for="' + CSS.escape(el.id) + '"]');
        if (label) return label.innerText.replace(/\s+/g, ' ').trim();
      }
      return '';
    }
    if (role === 'main') return '';
    if (role === 'dialog') {
      const heading = el.querySelector('h1,h2,h3');
      return heading ? heading.innerText.replace(/\s+/g, ' ').trim().slice(0, 160) : '';
    }
    return (el.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 160);
  }
  function roleOf(el) {
    const explicit = el.getAttribute('role');
    if (explicit && (interactiveRoles.has(explicit) || explicit === 'main' ||
        explicit === 'dialog' || structural.has(explicit))) return explicit;
    const tag = el.localName;
    if (tag === 'button') return 'button';
    if (tag === 'a') return 'link';
    if (tag === 'main') return 'main';
    if (tag === 'dialog') return 'dialog';
    if (/^h[1-6]$/.test(tag)) return 'heading';
    if (tag === 'p') return 'paragraph';
    if (tag === 'input') {
      const type = (el.getAttribute('type') || 'text').toLowerCase();
      if (type === 'checkbox') return 'checkbox';
      if (type === 'radio') return 'radio';
      return 'textbox';
    }
    if (tag === 'textarea') return 'textbox';
    if (tag === 'select') return 'combobox';
    return 'generic';
  }
  const nodes = [];
  let seq = 0;
  document.querySelectorAll('[data-ae-ref]').forEach(el => el.removeAttribute('data-ae-ref'));
  function walk(el, depth) {
    if (!el || el.nodeType !== 1) return;
    const tag = el.localName;
    if (['script','style','meta','link','title','head','svg','path'].includes(tag)) return;
    if (el.hasAttribute('hidden') || el.hasAttribute('data-private')) return;
    if (el.getAttribute('aria-hidden') === 'true') return;
    const style = window.getComputedStyle(el);
    if (style.display === 'none' || style.visibility === 'hidden') return;
    const role = roleOf(el);
    const isInteractive = interactiveRoles.has(role);
    const isMain = role === 'main';
    const isDialog = role === 'dialog';
    const isStructural = structural.has(role);
    if (isInteractive || isMain || isDialog || isStructural) {
      const ref = 'f1e' + (++seq);
      el.setAttribute('data-ae-ref', ref);
      nodes.push({indent: depth, role, name: nameOf(el, role), ref,
        pointer: style.cursor === 'pointer'});
    }
    for (const child of el.children) walk(child, depth + 1);
  }
  walk(document.body, 0);
  return nodes;
}"""

_ROLE_TARGET = re.compile(
    r"""^getByRole\((['"])(?P<role>.+?)\1(?:,\s*\{\s*name:\s*(['"])(?P<name>.*?)\3\s*\})?\)$"""
)
_TESTID_TARGET = re.compile(r"""^getByTestId\((['"])(?P<name>.+?)\1\)$""")
_LABEL_TARGET = re.compile(r"""^getByLabel\((['"])(?P<name>.+?)\1\)$""")
_TEXT_TARGET = re.compile(r"""^getByText\((['"])(?P<name>.+?)\1\)$""")


class BrowserCli:
    """Same command surface as PlaywrightCli, backed by Playwright's Python API."""

    def __init__(
        self,
        session: str,
        work_dir: Path,
        headless: bool = True,
        timeout: int = 4000,
    ) -> None:
        self.session = session
        self.work_dir = Path(work_dir)
        self.work_dir.mkdir(parents=True, exist_ok=True)
        self.output_dir = self.work_dir / "pw"
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.timeout = timeout
        self._opened = False
        self._closed = False
        self._snapshot_seq = 0
        self._pw = sync_playwright().start()
        try:
            self._browser = self._pw.chromium.launch(headless=headless)
            self._context = self._browser.new_context(viewport={"width": 1280, "height": 800})
            self._page = self._context.new_page()
            self._page.set_default_timeout(timeout)
        except Exception:
            self._pw.stop()
            raise

    @property
    def opened(self) -> bool:
        return self._opened

    @property
    def closed(self) -> bool:
        return self._closed

    def _url(self) -> str | None:
        try:
            return self._page.url
        except Error:
            return None

    def _title(self) -> str | None:
        try:
            return self._page.title()
        except Error:
            return None

    def _error(self, args, message: str, started: float | None = None) -> CommandResult:
        return CommandResult(
            args=args,
            code=1,
            error=message[:300],
            page_url=self._url(),
            page_title=self._title(),
            duration_s=round(time.monotonic() - (started or time.monotonic()), 3),
        )

    def _settle(self):
        try:
            self._page.wait_for_load_state("load", timeout=1500)
        except Error:
            pass

    def _locator(self, target: str):
        if re.fullmatch(r"f\d+e\d+", target):
            return self._page.locator(f'[data-ae-ref="{target}"]')
        match = _ROLE_TARGET.match(target)
        if match:
            role = match.group("role")
            name = match.group("name")
            if name:
                return self._page.get_by_role(role, name=name).first
            return self._page.get_by_role(role).first
        match = _TESTID_TARGET.match(target)
        if match:
            return self._page.get_by_test_id(match.group("name")).first
        match = _LABEL_TARGET.match(target)
        if match:
            return self._page.get_by_label(match.group("name")).first
        match = _TEXT_TARGET.match(target)
        if match:
            return self._page.get_by_text(match.group("name")).first
        return self._page.locator(target).first

    def _block(self, target: str, method: str, value: str | None = None, masked: bool = False):
        locator = self._locator(target)
        testid = None
        try:
            testid = locator.get_attribute("data-testid", timeout=400)
        except Error:
            testid = None
        if testid:
            expression = f"page.getByTestId({json.dumps(testid)})"
        elif target.startswith("getBy"):
            expression = f"page.{target}"
        else:
            expression = f"page.locator({json.dumps(target)})"
        if value is None:
            return f"await {expression}.{method}();"
        shown = "[masked]" if masked else value
        return f"await {expression}.{method}({json.dumps(shown)});"

    def _snapshot(self, args: list[str], blocks=None, started: float | None = None):
        start = started or time.monotonic()
        try:
            nodes = self._page.evaluate(SNAPSHOT_JS)
        except Error as exc:
            return self._error(args, f"{type(exc).__name__}: {exc}", start)
        lines = []
        for node in nodes:
            indent = "  " * int(node.get("indent") or 0)
            name = node.get("name") or ""
            if name:
                escaped = str(name).replace("\\", "\\\\").replace('"', '\\"')
                lines.append(f'{indent}- {node["role"]} "{escaped}" [ref={node["ref"]}]')
            else:
                lines.append(f"{indent}- {node['role']} [ref={node['ref']}]")
        text = "\n".join(lines) + ("\n" if lines else "")
        self._snapshot_seq += 1
        path = self.output_dir / f"page-{self._snapshot_seq:03d}.yml"
        path.write_text(text, encoding="utf-8")
        return CommandResult(
            args=args,
            code=0,
            stdout="",
            blocks=list(blocks or []),
            snapshot_path=path,
            page_url=self._url(),
            page_title=self._title(),
            duration_s=round(time.monotonic() - start, 3),
        )

    def _navigate(self, args: list[str], url: str):
        started = time.monotonic()
        try:
            self._page.goto(url, wait_until="load")
            self._settle()
        except Error as exc:
            return self._error(args, f"{type(exc).__name__}: {exc}", started)
        block = f"await page.goto({json.dumps(url)});"
        return self._snapshot(args, [block], started)

    def open(self, url: str | None = None) -> CommandResult:
        if not url:
            return self._error(["open"], "open needs a URL")
        result = self._navigate(["open", url], url)
        self._opened = result.ok
        return result

    def goto(self, url: str) -> CommandResult:
        return self._navigate(["goto", url], url)

    def snapshot(self, target: str | None = None) -> CommandResult:
        args = ["snapshot"] + ([target] if target else [])
        return self._snapshot(args)

    def find(self, pattern: str) -> CommandResult:
        started = time.monotonic()
        snapshot = self._snapshot(["find", pattern], [], started)
        if not snapshot.ok or snapshot.snapshot_path is None:
            return snapshot
        text = snapshot.snapshot_path.read_text(encoding="utf-8")
        matcher = None
        match = re.fullmatch(r"/(.*)/([a-z]*)", pattern)
        if match:
            flags = re.I if "i" in match.group(2) else 0
            try:
                matcher = re.compile(match.group(1), flags)
            except re.error:
                matcher = None
        lines = []
        for raw in text.splitlines():
            node = re.match(r'^\s*-\s+(\w+)(?:\s+"(.*?)")?\s+\[ref=([^\]]+)\]$', raw)
            if not node or node.group(1) not in INTERACTIVE_ROLES:
                continue
            name = node.group(2) or ""
            matched = bool(matcher.search(name)) if matcher else pattern.lower() in name.lower()
            if matched:
                lines.append(f'{node.group(1)} "{name}" [ref={node.group(3)}]')
        return CommandResult(
            args=["find", pattern],
            code=0,
            stdout="\n".join(lines) if lines else "no matches",
            page_url=self._url(),
            page_title=self._title(),
            duration_s=round(time.monotonic() - started, 3),
        )

    def click(self, target: str) -> CommandResult:
        started = time.monotonic()
        try:
            locator = self._locator(target)
            block = self._block(target, "click")
            locator.click(timeout=self.timeout)
            self._settle()
        except Error as exc:
            return self._error(["click", target], f"{type(exc).__name__}: {exc}", started)
        return self._snapshot(["click", target], [block], started)

    def fill(self, target: str, value: str, submit: bool = False) -> CommandResult:
        started = time.monotonic()
        try:
            locator = self._locator(target)
            masked = "密码" in target or "password" in target.lower()
            try:
                masked = masked or locator.get_attribute("type", timeout=300) == "password"
            except Error:
                pass
            block = self._block(target, "fill", value, masked=masked)
            locator.fill(value, timeout=self.timeout)
            if submit:
                locator.press("Enter")
            self._settle()
        except Error as exc:
            return self._error(["fill", target], f"{type(exc).__name__}: {exc}", started)
        return self._snapshot(["fill", target], [block], started)

    def check(self, target: str) -> CommandResult:
        started = time.monotonic()
        try:
            locator = self._locator(target)
            block = self._block(target, "check")
            locator.check(timeout=self.timeout)
            self._settle()
        except Error as exc:
            return self._error(["check", target], f"{type(exc).__name__}: {exc}", started)
        return self._snapshot(["check", target], [block], started)

    def select(self, target: str, value: str) -> CommandResult:
        started = time.monotonic()
        try:
            locator = self._locator(target)
            block = self._block(target, "selectOption", value)
            locator.select_option(value, timeout=self.timeout)
            self._settle()
        except Error as exc:
            return self._error(["select", target], f"{type(exc).__name__}: {exc}", started)
        return self._snapshot(["select", target], [block], started)

    def press(self, key: str) -> CommandResult:
        started = time.monotonic()
        try:
            self._page.keyboard.press(key)
            self._settle()
        except Error as exc:
            return self._error(["press", key], f"{type(exc).__name__}: {exc}", started)
        return self._snapshot(
            ["press", key], [f"await page.keyboard.press({json.dumps(key)});"], started
        )

    def hover(self, target: str) -> CommandResult:
        started = time.monotonic()
        try:
            locator = self._locator(target)
            block = self._block(target, "hover")
            locator.hover(timeout=self.timeout)
            self._settle()
        except Error as exc:
            return self._error(["hover", target], f"{type(exc).__name__}: {exc}", started)
        return self._snapshot(["hover", target], [block], started)

    def generate_locator(self, target: str) -> CommandResult:
        started = time.monotonic()
        try:
            locator = self._locator(target)
            testid = locator.get_attribute("data-testid", timeout=400)
            if testid:
                expression = f'page.getByTestId("{testid}")'
            else:
                role = locator.evaluate(
                    "el => el.getAttribute('role') || (el.localName === 'button' ? 'button' : "
                    "el.localName === 'a' ? 'link' : el.localName === 'input' ? 'textbox' : "
                    "el.localName)"
                )
                name = locator.get_attribute("aria-label") or ""
                expression = (
                    f'page.getByRole("{role}", {{ name: "{name}" }})'
                    if name
                    else f'page.getByRole("{role}")'
                )
        except Error as exc:
            return self._error(
                ["generate-locator", target], f"{type(exc).__name__}: {exc}", started
            )
        return CommandResult(
            args=["generate-locator", target, "--raw"],
            code=0,
            stdout=expression,
            page_url=self._url(),
            page_title=self._title(),
            duration_s=round(time.monotonic() - started, 3),
        )

    def console(self, min_level: str = "error") -> CommandResult:
        return CommandResult(args=["console", min_level], code=0, stdout="", page_url=self._url())

    def close(self) -> CommandResult:
        if self._closed:
            return CommandResult(args=["close"], code=0)
        self._closed = True
        self._opened = False
        try:
            self._context.close()
        except Error:
            pass
        try:
            self._browser.close()
        except Error:
            pass
        try:
            self._pw.stop()
        except Exception:
            pass
        return CommandResult(args=["close"], code=0)
