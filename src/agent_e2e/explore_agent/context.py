"""Manifest and optional background material for the offline exploration agent."""

import json
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

REQUIRED_MANIFEST_KEYS = ("case_id", "feature", "case_slug", "goal")
OPTIONAL_DOCS = ("kb-digest.md", "feature-notes.md", "api-setup-summary.md")


def slug_for_key(key: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9]+", "_", key.strip()).strip("_")
    if not slug:
        raise ValueError("case_id must contain letters or digits")
    return slug.upper()


def _origin(value) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ValueError("manifest origin must be a URL string")
    parsed = urlsplit(value.strip())
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("manifest origin must be an HTTP(S) origin without credentials or query")
    return value.strip().rstrip("/")


@dataclass(frozen=True)
class ExploreContext:
    case_id: str
    feature: str
    case_slug: str
    goal: str
    context_dir: Path
    case_yaml_path: Path | None
    profile: str | None
    headless: bool
    notes: list[str]
    doc_paths: dict[str, Path]
    origin: str | None = None


def load_context(context_dir: Path) -> ExploreContext:
    context_dir = Path(context_dir)
    manifest_path = context_dir / "manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Missing manifest.json: {manifest_path}")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError("manifest.json is not valid JSON") from exc
    if not isinstance(manifest, dict):
        raise ValueError("manifest.json must contain an object")
    missing = [key for key in REQUIRED_MANIFEST_KEYS if not str(manifest.get(key) or "").strip()]
    if missing:
        raise ValueError("manifest.json is missing fields: " + ", ".join(missing))
    case_id = str(manifest["case_id"]).strip()
    if not re.fullmatch(r"[A-Z][A-Z0-9_-]{2,31}", case_id):
        raise ValueError("case_id must be an uppercase identifier")
    expected_slug = slug_for_key(case_id)
    case_slug = str(manifest["case_slug"]).strip()
    if case_slug != expected_slug:
        raise ValueError(
            f"case_slug does not match case_id: manifest={case_slug!r} expected={expected_slug!r}"
        )
    case_yaml = context_dir / "case.yaml"
    doc_paths = {
        name: context_dir / name for name in OPTIONAL_DOCS if (context_dir / name).is_file()
    }
    notes = manifest.get("notes", [])
    if not isinstance(notes, list):
        raise ValueError("manifest notes must be a list of strings")
    profile = manifest.get("profile")
    if profile is not None and not isinstance(profile, str):
        raise ValueError("manifest profile must be a string")
    headless = manifest.get("headless", True)
    if not isinstance(headless, bool):
        raise ValueError("manifest headless must be a boolean")
    return ExploreContext(
        case_id=case_id,
        feature=str(manifest["feature"]).strip(),
        case_slug=case_slug,
        goal=str(manifest["goal"]).strip(),
        context_dir=context_dir,
        case_yaml_path=case_yaml if case_yaml.is_file() else None,
        profile=profile.strip() if profile and profile.strip() else None,
        headless=headless,
        notes=[str(note) for note in notes if str(note).strip()],
        doc_paths=doc_paths,
        origin=_origin(manifest.get("origin")),
    )
