"""Controlled experiment for a candidate test edit, with a real negative control."""

import difflib
import shutil
from html import escape
from pathlib import Path
from tempfile import TemporaryDirectory

from .guard import verdict
from .report import save_json
from .runner import DEMO, run_suite

ORDER = DEMO / "test_offer.py"
ORIGINAL = 'page.get_by_role("button", name="Add to basket")'
STABLE = 'page.get_by_test_id("buy-print")'


def reference_patch(source: str) -> str:
    """A known one-line change, deliberately independent of a model or network."""
    if source.count(ORIGINAL) != 1:
        raise ValueError("Fixture changed. Review the reference patch.")
    return source.replace(ORIGINAL, STABLE)


def matches(data: dict, expected: str, repeats: int) -> bool:
    """An infrastructure failure or an unrelated assertion must never satisfy a control."""
    if len(data["cases"]) != 1 or len(data["attempts"]) != repeats:
        return False
    if expected == "pass":
        return data["ok"]
    attempt = data["attempts"][0]
    if attempt["exit"] != 1 or len(attempt["cases"]) != 1:
        return False
    case = attempt["cases"][0]
    if case["phases"] != {"setup": "passed", "call": "failed", "teardown": "passed"}:
        return False
    errors = [op for op in case["ops"] if op["status"] == "failed"]
    if len(errors) != 1:
        return False
    error = errors[0]
    if expected == "drift":
        return (
            error["kind"] == "click"
            and error["step"] == "choose"
            and error.get("error") == "TimeoutError"
        )
    return (
        expected == "regression"
        and error["kind"] == "check_text"
        and error["label"] == "Total"
        and error.get("expected") == "$36.00"
        and error.get("actual") == "$40.00"
        and len(case["ops"]) == 8
    )


def benchmark(root: Path, candidate: Path | None = None) -> bool:
    original = ORDER.read_text(encoding="utf-8")
    patch = candidate.read_text(encoding="utf-8") if candidate else reference_patch(original)
    policy = verdict(original, patch)
    weak = original.replace('"$36.00"', '"$40.00"')
    rejects_weak = not verdict(original, weak)["allowed"]
    result = {
        "candidate": "user" if candidate else "reference",
        "guard": policy,
        "blocks_changed_total": rejects_weak,
        "checks": [],
    }
    if policy["allowed"]:
        print(
            "Two intentional failures are expected (button drift and incorrect total).", flush=True
        )
        diff = difflib.unified_diff(
            original.splitlines(keepends=True),
            patch.splitlines(keepends=True),
            fromfile="original/test_offer.py",
            tofile="candidate/test_offer.py",
        )
        (root / "change.diff").write_text("".join(diff), encoding="utf-8")
        with TemporaryDirectory(prefix="agent-e2e-") as tmp:
            copy = Path(tmp) / ORDER.name
            copy.write_text(patch, encoding="utf-8")
            shutil.copyfile(ORDER.with_suffix(".yaml"), copy.with_suffix(".yaml"))
            # Always run the original and the candidate independently.
            trials = [
                ("baseline", "Original on base", ORDER, "base", "pass", 1),
                ("drift", "Renamed button breaks the original", ORDER, "drift", "drift", 1),
                ("compatible", "Candidate on base", copy, "base", "pass", 1),
                ("repeat", "Candidate on renamed button", copy, "drift", "pass", 3),
                ("regression", "Candidate detects incorrect total", copy, "bug", "regression", 1),
            ]
            for key, title, script, version, expected, count in trials:
                print(f"\n[{key}] {title} · expect {expected} × {count}", flush=True)
                data = run_suite(
                    [str(script)],
                    root / key,
                    variant=version,
                    repeat=count,
                    brief=True,
                    suite_root=script.parent,
                )
                ok = matches(data, expected, count)
                result["checks"].append(
                    {
                        "key": key,
                        "title": title,
                        "expected": expected,
                        "observed": data["exits"],
                        "seconds": round(sum(a["seconds"] for a in data["attempts"]), 2),
                        "ok": ok,
                    }
                )
    result["ok"] = bool(
        policy["allowed"]
        and rejects_weak
        and result["checks"]
        and all(check["ok"] for check in result["checks"])
    )
    save_json(root / "bench.json", result)
    rows = "".join(
        f'<a href="{check["key"]}/index.html"><span>{escape(check["title"])}</span>'
        f"<code>{escape(str(check['observed']))}</code>"
        f"<b>{'✓ Matched' if check['ok'] else '✕ Review'}</b></a>"
        for check in result["checks"]
    )
    state = "Controls verified" if result["ok"] else "Review required"
    (root / "index.html").write_text(
        f"""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Repair experiment</title>
<style>body{{font:16px/1.55 system-ui;color:#17343a;margin:7vh auto;background:#f1f5f4;width:min(90%,860px)}}
h1{{font-size:clamp(30px,5vw,46px);letter-spacing:-1.5px;margin:.25em 0}}code{{color:#446574}}
section{{background:white;border-radius:16px;padding:8px 24px;margin:30px 0}}
section a{{display:grid;grid-template-columns:1fr 20% 110px;gap:8px;padding:20px 0;text-decoration:none;
border-bottom:1px solid #dde4e4;color:inherit}}a{{color:#106d53}}a:hover{{text-decoration:underline}}
section a:last-child{{border:0}}@media(max-width:620px){{section a{{display:flex;flex-direction:column}}}}</style>
<code>AGENT E2E / REPAIR EXPERIMENT / {result["candidate"].upper()}</code>
<h1>{state}</h1><p>Guard · {escape(policy["reason"])}<br>Changed expected price blocked · {rejects_weak}</p>
<section>{rows or "<p>Candidate rejected before execution.</p>"}</section>
<p>Each row opens the corresponding run. The numbers are pytest exit codes.
Two deliberate failures prove the renamed button broke the old test and the repaired test
still catches a wrong price.</p><a href="bench.json">Experiment JSON</a>
{' · <a href="change.diff">Review patch</a>' if rows else ""}</html>""",
        encoding="utf-8",
    )
    print(f"\n{state} · {root / 'index.html'}")
    return result["ok"]
