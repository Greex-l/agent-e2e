"""Playwright CLI wrapper and command result parsing, adapted for local demos."""

import json
import re
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

COMMAND_TIMEOUT_S = 120
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]|\x1b\][^\x07]*(?:\x07|\x1b\\)")
_CODE_BLOCK_RE = re.compile(r"```(?:js|javascript)\s*\n(.*?)```", re.S)
_INLINE_YAML_RE = re.compile(r"###\s*Snapshot\s*\n+```yaml\s*\n(.*?)```", re.S)
_SNAPSHOT_LINK_RE = re.compile(r"\[Snapshot\]\(([^)]+)\)")
_PAGE_URL_RE = re.compile(r"-\s*Page URL:\s*(\S+)")
_PAGE_TITLE_RE = re.compile(r"-\s*Page Title:\s*(.+)")


def strip_ansi(text: str) -> str:
    return _ANSI_RE.sub("", text)


def parse_code_blocks(stdout: str) -> list[str]:
    blocks: list[str] = []
    for part in stdout.split("### Ran Playwright code")[1:]:
        match = _CODE_BLOCK_RE.search(part)
        if match:
            blocks.append(match.group(1).strip())
    return blocks


def parse_page_meta(stdout: str) -> tuple[str | None, str | None]:
    url = _PAGE_URL_RE.search(stdout)
    title = _PAGE_TITLE_RE.search(stdout)
    return (url.group(1) if url else None, title.group(1).strip() if title else None)


def parse_snapshot_link(stdout: str, cwd: Path) -> Path | None:
    match = _SNAPSHOT_LINK_RE.search(stdout)
    if not match:
        return None
    path = Path(match.group(1).strip())
    return path if path.is_absolute() else cwd / path


def parse_inline_yaml(stdout: str) -> str | None:
    match = _INLINE_YAML_RE.search(stdout)
    if not match:
        return None
    text = match.group(1).strip()
    return text if text else None


def _snapshot_has_content(path: Path | None) -> bool:
    if path is None:
        return False
    try:
        return path.exists() and path.stat().st_size > 2
    except OSError:
        return False


@dataclass
class CommandResult:
    args: list[str]
    code: int
    stdout: str = ""
    stderr: str = ""
    blocks: list[str] = field(default_factory=list)
    snapshot_path: Path | None = None
    page_url: str | None = None
    page_title: str | None = None
    error: str | None = None
    duration_s: float = 0.0

    @property
    def ok(self) -> bool:
        return self.code == 0 and not self.error


class PlaywrightCli:
    """Session-bound playwright-cli runner. Session names stay case-local."""

    def __init__(self, session: str, work_dir: Path, headless: bool = True) -> None:
        self.session = session
        self.work_dir = Path(work_dir)
        self.work_dir.mkdir(parents=True, exist_ok=True)
        self.output_dir = self.work_dir / "pw"
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.config_path = self._make_session_config(headless)
        self._binary = self._resolve_binary()
        self._opened = False
        self._closed = False
        self._last_snapshot: Path | None = None

    @staticmethod
    def _resolve_binary() -> list[str]:
        executable = shutil.which("playwright-cli")
        if executable:
            return [executable]
        npx = shutil.which("npx.cmd") or shutil.which("npx")
        if npx:
            return [npx, "playwright", "cli"]
        raise ValueError("Install the separate playwright-cli package before exploring")

    def _make_session_config(self, headless: bool) -> Path:
        path = self.work_dir / "pw.config.json"
        path.write_text(
            json.dumps({"outputDir": str(self.output_dir), "headless": bool(headless)}, indent=2),
            encoding="utf-8",
        )
        return path

    def _snapshot_inventory(self) -> set[Path]:
        if not self.output_dir.exists():
            return set()
        return set(self.output_dir.glob("page-*.yml"))

    def _pick_new_snapshot(self, before: set[Path]) -> Path | None:
        new = self._snapshot_inventory() - before
        return max(new, key=lambda path: path.stat().st_mtime) if new else None

    def run(self, args: list[str], timeout: float = COMMAND_TIMEOUT_S) -> CommandResult:
        command = [*self._binary, f"-s={self.session}", *args]
        before = self._snapshot_inventory()
        started = time.monotonic()
        try:
            proc = subprocess.run(
                command,
                cwd=str(self.work_dir),
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
            )
            code = proc.returncode
            out = strip_ansi(proc.stdout or "")
            err = strip_ansi(proc.stderr or "")
        except subprocess.TimeoutExpired:
            return CommandResult(
                args=args,
                code=-1,
                error=f"timeout after {timeout}s",
                duration_s=time.monotonic() - started,
            )
        except FileNotFoundError as exc:
            return CommandResult(
                args=args,
                code=-1,
                error=f"binary not found: {exc}",
                duration_s=time.monotonic() - started,
            )
        duration = time.monotonic() - started
        blocks = parse_code_blocks(out)
        snapshot = parse_snapshot_link(out, self.work_dir)
        if not _snapshot_has_content(snapshot):
            inline = parse_inline_yaml(out)
            if inline:
                target = self.output_dir / f"inline-{int(time.time() * 1000)}.yml"
                try:
                    target.write_text(inline, encoding="utf-8")
                    snapshot = target
                except OSError:
                    snapshot = None
        if not _snapshot_has_content(snapshot):
            snapshot = self._pick_new_snapshot(before)
        if not _snapshot_has_content(snapshot):
            snapshot = self._last_snapshot
        else:
            self._last_snapshot = snapshot
        url, title = parse_page_meta(out)
        error = None
        if code != 0:
            tail = (err or out).strip().splitlines()
            error = " | ".join(tail[-3:])[:400] if tail else f"exit code {code}"
        return CommandResult(
            args=args,
            code=code,
            stdout=out,
            stderr=err,
            blocks=blocks,
            snapshot_path=snapshot,
            page_url=url,
            page_title=title,
            error=error,
            duration_s=duration,
        )

    def open(self, url: str | None = None) -> CommandResult:
        args = ["open"]
        if url:
            args.append(url)
        args += ["--config", str(self.config_path)]
        result = self.run(args)
        self._opened = result.ok
        return result

    def goto(self, url: str) -> CommandResult:
        return self.run(["goto", url])

    def snapshot(self, target: str | None = None) -> CommandResult:
        args = ["snapshot"]
        if target:
            args.append(target)
        return self.run(args)

    def find(self, pattern: str) -> CommandResult:
        return self.run(["find", pattern])

    def click(self, target: str) -> CommandResult:
        return self.run(["click", target])

    def fill(self, target: str, text: str, submit: bool = False) -> CommandResult:
        args = ["fill", target, text]
        if submit:
            args.append("--submit")
        return self.run(args)

    def select(self, target: str, value: str) -> CommandResult:
        return self.run(["select", target, value])

    def press(self, key: str) -> CommandResult:
        return self.run(["press", key])

    def hover(self, target: str) -> CommandResult:
        return self.run(["hover", target])

    def check(self, target: str) -> CommandResult:
        return self.run(["check", target])

    def generate_locator(self, target: str) -> CommandResult:
        return self.run(["generate-locator", target, "--raw"])

    def console(self, min_level: str = "error") -> CommandResult:
        return self.run(["console", min_level])

    def close(self) -> CommandResult:
        result = self.run(["close"])
        self._opened = False
        self._closed = True
        return result

    @property
    def opened(self) -> bool:
        return self._opened

    @property
    def closed(self) -> bool:
        return self._closed
