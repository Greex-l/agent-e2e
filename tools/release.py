"""Review the Git index and optionally package only the reviewed files."""

import argparse
import re
import subprocess
import sys
from pathlib import Path, PurePosixPath
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
TOP = {
    ".gitignore",
    ".gitattributes",
    "README.md",
    "README.zh-CN.md",
    "pyproject.toml",
    "AGENTS.md",
    "LICENSE",
    "CONTRIBUTING.md",
    "SECURITY.md",
    "Jenkinsfile",
    "Jenkinsfile.parallel",
}
TYPES = {
    "src": {".md", ".py", ".yaml", ".html", ".js", ".css"},
    "tests": {".py"},
    "tools": {".py"},
    "docs": {".md"},
    "examples": {".md", ".json", ".jsonl", ".html", ".diff", ".png"},
    ".agents": {".md"},
    ".github": {".yml", ".yaml", ".md"},
}
REQUIRED = {
    "README.md",
    "README.zh-CN.md",
    "AGENTS.md",
    "pyproject.toml",
    ".gitignore",
    ".agents/skills/repair-e2e/SKILL.md",
    ".agents/skills/maintain-e2e/SKILL.md",
    "tools/local_model.py",
    "docs/maintenance.png",
    ".agents/skills/author-e2e/SKILL.md",
    "src/agent_e2e/web/report.html",
    "src/agent_e2e/web/shop.html",
    "src/agent_e2e/cli.py",
    ".github/workflows/ci.yml",
    "Jenkinsfile",
    "tools/ci.py",
    "src/agent_e2e/web/maintenance.html",
}
PATTERNS = {
    "private key": r"-----BEGIN (?:\w+ )?PRIVATE KEY-----",
    "access key": r"(?:gh[pousr]_|github_pat_|sk-[a-z0-9_-]*|AKIA)[a-z0-9_-]{20,}",
    "literal credential": r"""(?:password|api[_-]?key|secret|access_token)\s*[:=]\s*['"][^'"\s]{6,}['"]""",
    "local path": r"\b[A-Z]:[/\\](?:users|work|projects|pythonproject)[/\\]|/(?:home|Users)/[\w.-]+/",
    "network share": r"https?://(?:10\.\d+|192\.168|172\.(?:1[6-9]|2\d|3[01]))\.",
}


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


def staged():
    files = {}
    for line in git("ls-files", "-s", "-z").split(b"\0"):
        if not line:
            continue
        header, raw = line.split(b"\t", 1)
        mode, oid, stage = header.decode().split()
        name = raw.decode("utf-8")
        if mode not in {"100644", "100755"} or stage != "0":
            raise ValueError(f"Unexpected Git entry: {name}")
        files[name] = git("cat-file", "blob", oid)
    return files


def problems(files):
    for missing in sorted(REQUIRED - files.keys()):
        yield f"Missing required file: {missing}"
    for name, body in files.items():
        path = PurePosixPath(name)
        if name in {"docs/report.png", "docs/maintenance.png"} or (
            name.startswith("examples/results/") and path.suffix == ".png"
        ):
            if not body.startswith(b"\x89PNG\r\n\x1a\n") or len(body) > 1_000_000:
                yield f"Unexpected preview: {name}"
            continue
        if name not in TOP and path.suffix not in TYPES.get(path.parts[0], set()):
            yield f"File needs review: {name}"
            continue
        try:
            content = body.decode("utf-8")
        except UnicodeDecodeError:
            yield f"Unexpected binary: {name}"
            continue
        for label, pattern in PATTERNS.items():
            if re.search(pattern, content, re.I):
                yield f"Review {label}: {name}"
        if path.suffix == ".md":
            for target in re.findall(r"\]\(([^)]+)\)", content):
                link = target.split("#")[0]
                if not link or "://" in link:
                    continue
                local = (ROOT / path.parent / link).resolve()
                if (
                    not local.is_relative_to(ROOT)
                    or local.relative_to(ROOT).as_posix() not in files
                ):
                    yield f"Broken local link: {name} -> {link}"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--zip", action="store_true")
    args = parser.parse_args()
    files = staged()
    issues = list(problems(files))
    if issues:
        print("\n".join(issues), file=sys.stderr)
        return 1
    print(f"Reviewed {len(files)} staged files. Inspect the preview and diff before publishing.")
    if args.zip:
        archive = ROOT / "dist" / "agent-e2e-source.zip"
        archive.parent.mkdir(exist_ok=True)
        with ZipFile(archive, "w", compression=ZIP_DEFLATED) as z:
            for name, body in files.items():
                z.writestr("agent-e2e/" + name, body)
        print(archive)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
