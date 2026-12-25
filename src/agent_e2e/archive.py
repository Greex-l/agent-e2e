"""Append-only archive for raw exploration and Playwright CLI artifacts.

Files under ``<base>/cli_source/<KEY>/`` are provenance only. Tests and runtime
code must never import or execute anything from this folder.
"""

import hashlib
import json
import re
from datetime import UTC, datetime
from pathlib import Path

MAX_ARTIFACT_CHARS = 200_000
MAX_BLOCK_CHARS = 20_000


def _stamp() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class CliSourceArchive:
    """Keep raw CLI blocks and exploration artifacts without rewriting history."""

    def __init__(self, base: str | Path, key: str):
        self.base = Path(base)
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", key):
            raise ValueError("Archive key must be a simple case identifier")
        self.key = key
        self.folder = self.base / "cli_source" / key
        self.path = self.folder / "cli_generated.md"
        self.index = self.folder / "index.jsonl"

    def _ensure_doc(self):
        self.folder.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            self.path.write_text(
                f"# {self.key} CLI source archive (append-only)\n\n"
                "Raw Playwright CLI blocks and notes recorded in execution order. "
                "Tests never import this folder.\n",
                encoding="utf-8",
            )

    def append_section(self, title: str):
        self._ensure_doc()
        clean = " ".join(str(title).split())[:160]
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(f"\n## {clean}\n\n")

    def append_blocks(self, blocks, secrets=()):
        blocks = [str(block) for block in blocks or [] if str(block).strip()]
        if not blocks:
            return
        self._ensure_doc()
        hidden = [secret for secret in secrets if isinstance(secret, str) and len(secret) >= 3]
        with self.path.open("a", encoding="utf-8") as handle:
            for block in blocks:
                text = block[:MAX_BLOCK_CHARS]
                for secret in hidden:
                    text = text.replace(secret, "[masked]")
                handle.write(f"```js\n{text}\n```\n\n")

    def append_note(self, text: str):
        self._ensure_doc()
        clean = " ".join(str(text).split())[:400]
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(f"Note: {clean}\n\n")

    def append_artifact(self, name: str, content: str, *, source: str = "") -> Path:
        """Store one raw artifact append-only and return the immutable copy."""
        self.folder.mkdir(parents=True, exist_ok=True)
        if not isinstance(content, str):
            raise ValueError("Archive content must be text")
        clean_name = re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("._") or "artifact.txt"
        text = content[:MAX_ARTIFACT_CHARS]
        seq = 1
        while (self.folder / f"{seq:04d}-{clean_name}").exists():
            seq += 1
        target = self.folder / f"{seq:04d}-{clean_name}"
        target.write_text(text, encoding="utf-8")
        entry = {
            "ts": _stamp(),
            "name": clean_name,
            "file": target.name,
            "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
            "chars": len(text),
            "truncated": len(content) > len(text),
            "source": str(source)[:160],
        }
        with self.index.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
        return target
