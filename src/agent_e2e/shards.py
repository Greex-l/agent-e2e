"""Materialize a disposable suite and balance independent case files over browser processes."""

import ast
import json
import shutil
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path

import yaml

from .evidence import load_plan
from .report import save_json
from .runner import DEMO, run_suite

SCENARIOS = Path(__file__).with_name("scenarios")
FLAKY = Path(__file__).with_name("flaky")


@dataclass(frozen=True)
class Case:
    file: Path
    key: str
    title: str
    feature: str
    owner: str = ""


def _fixture_parameters(node: ast.FunctionDef) -> set[str]:
    names = {arg.arg for arg in node.args.posonlyargs + node.args.args + node.args.kwonlyargs}
    names -= {"self", "cls", "ui", "page"}
    for decorator in node.decorator_list:
        if (
            isinstance(decorator, ast.Call)
            and isinstance(decorator.func, ast.Attribute)
            and decorator.func.attr == "parametrize"
            and decorator.args
        ):
            first = decorator.args[0]
            if isinstance(first, ast.Constant) and isinstance(first.value, str):
                names -= {item.strip() for item in first.value.split(",")}
            elif isinstance(first, (ast.List, ast.Tuple)):
                names -= {
                    item.value
                    for item in first.elts
                    if isinstance(item, ast.Constant) and isinstance(item.value, str)
                }
    return names


def _expects_fixture(case: Case) -> bool:
    """Identify cases that declare or receive owned-data fixtures."""
    plan = load_plan(case.file.with_suffix(".yaml"))
    source = case.file.read_text(encoding="utf-8")
    if (
        plan.get("basket")
        or plan.get("fixture")
        or plan.get("data_factory")
        or "saved_basket" in source
        or "seed_" in source
        or "getfixturevalue" in source
    ):
        return True
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return True
    return any(
        isinstance(node, ast.FunctionDef)
        and node.name.startswith("test_")
        and _fixture_parameters(node)
        for node in ast.walk(tree)
    )


def matrix(dest: Path, count: int):
    """Cover quantities 1..50 with both a valid and invalid code."""
    if not 0 <= count <= 100:
        raise ValueError("The print shop has 100 distinct basket combinations")
    template = SCENARIOS / "test_basket.py"
    prototype = load_plan(template.with_suffix(".yaml"))
    for i in range(count):
        qty, valid = i // 2 + 1, i % 2 == 0
        case = f"basket_{i + 1:03}"
        path = dest / f"test_{case}.py"
        if path.exists() or path.with_suffix(".yaml").exists():
            raise ValueError(f"Case already exists: {case}")
        shutil.copyfile(template, path)
        code = "PAPER10" if valid else "EXPIRED"
        discount = 4 * qty if valid else 0
        plan = {
            **prototype,
            "id": f"BASKET-{i + 1:03}",
            "title": f"Restore {qty} × Dune Light · {code}",
            "feature": "restore",
            "basket": {
                "quantity": qty,
                "code": code,
                "message": "10% discount applied" if valid else "Code not recognized",
                "subtotal": f"{40 * qty:.2f}",
                "discount": f"{discount:.2f}",
                "total": f"{40 * qty - discount:.2f}",
            },
        }
        for k in ("subtotal", "discount", "total"):
            plan["basket"][k] = "$" + plan["basket"][k]
        path.with_suffix(".yaml").write_text(
            yaml.safe_dump(plan, allow_unicode=True, sort_keys=False), encoding="utf-8"
        )


def prepare(source: Path | None, dest: Path, baskets: int) -> list[Case]:
    """Keep helper modules next to cases. No .git, environments, state files or private profiles."""
    root = (source or DEMO).resolve()
    if not root.is_dir():
        raise ValueError("Suite must be a directory")
    dest.mkdir(parents=True, exist_ok=True)
    for path in root.rglob("*"):
        rel = path.relative_to(root)
        if any(
            part.startswith(".") or part in {"artifacts", "node_modules", "venv", "__pycache__"}
            for part in rel.parts
        ):
            continue
        if not path.is_file() or path.suffix not in {".py", ".yaml"}:
            continue
        if not path.resolve().is_relative_to(root) or path.is_symlink():
            raise ValueError("Linked suite files are not supported")
        if path.suffix == ".yaml" and not path.name.startswith("test_"):
            continue
        (dest / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, dest / rel)
    if baskets:
        matrix(dest, baskets)
    cases = []
    seen = set()
    for test in sorted(dest.rglob("test_*.py")):
        plan = load_plan(test.with_suffix(".yaml"))
        case_id = plan["id"]
        if case_id in seen:
            raise ValueError(f"Duplicate case ID {case_id}")
        seen.add(case_id)
        area = plan.get("feature", test.parent.name if test.parent != dest else "checkout")
        cases.append(Case(test, case_id, plan["title"], str(area), str(plan.get("owner", ""))))
    if not cases:
        raise ValueError("No paired test_*.py and YAML plans discovered")
    return cases


def partition(cases: list[Case], size: int, timings: dict) -> list[list[Case]]:
    """Longest estimated processing time first. Break ties by size then slot number."""
    groups = [[] for _ in range(min(size, len(cases)))]
    costs = [0.0] * len(groups)

    def weight(c):
        return max(1.0, float(timings.get(c.key, 1000)))

    for case in sorted(cases, key=lambda c: (-weight(c), c.key)):
        index = min(range(len(groups)), key=lambda i: (costs[i], len(groups[i]), i))
        groups[index].append(case)
        costs[index] += weight(case)
    return [sorted(group, key=lambda c: c.file.name) for group in groups]


def classify(record: dict):
    if record["phases"].get("setup") != "passed" or record["phases"].get("teardown") != "passed":
        return "fixture"
    bad = next((op for op in record["ops"] if op["status"] == "failed"), None)
    if not bad:
        return "unresolved"
    if bad["kind"].startswith("check_"):
        return "product-review"
    if bad["kind"] in {"click", "fill"}:
        category = bad.get("error_category")
        if category in {"intercepted", "detached", "not-actionable"}:
            return "interaction-review"
        if bad.get("error") == "TimeoutError" or category in {"timeout", "strict-mode"}:
            return "locator-review"
    return "execution"


def inspect_group(
    group: list[Case], data: dict, folder: str, *, require_cleanup: bool = False
) -> list[dict]:
    rows = []
    expected = {c.key for c in group}
    unexpected = any(
        any(r.get("plan", {}).get("id") not in expected for r in attempt["cases"])
        for attempt in data["attempts"]
    )
    for case in group:
        records = []
        for attempt in data["attempts"]:
            matches = [r for r in attempt["cases"] if r.get("plan", {}).get("id") == case.key]
            records.append(matches[0] if len(matches) == 1 else None)
        history = [r["status"] if r else "missing" for r in records]
        bad = [(i, r) for i, r in enumerate(records) if r and r["status"] == "failed"]
        issues = [classify(r) for _, r in bad]
        unsafe = unexpected or any(x not in (0, 1) for x in data["exits"])
        if unsafe or not records or not set(history) <= {"passed", "failed"}:
            status = "blocked"
        elif bad:
            status = "unstable" if "passed" in history else "failed"
        else:
            status = "passed"
        reason = next((r for r in issues if r != "locator-review"), issues[0] if issues else status)
        fixture_expected = require_cleanup and _expects_fixture(case)
        row = {
            "id": case.key,
            "title": case.title,
            "feature": case.feature,
            "owner": case.owner,
            "status": status,
            "history": history,
            "reason": reason,
            "folder": folder,
            "failures": [],
            "ms": round(
                sum(sum(p["ms"] for p in r["ops"]) for r in records if r) / max(1, len(records))
            ),
            "created": 0,
            "cleaned": 0,
            "cleanup": "unknown" if fixture_expected else "verified",
        }
        for r in records:
            if r:
                row["created"] += sum(
                    e["kind"] == "setup" and e.get("status") == 201 for e in r["signals"]
                )
                row["cleaned"] += sum(
                    e["kind"] == "cleanup"
                    and e.get("verify") == 404
                    and e.get("status") in (204, 404)
                    for e in r["signals"]
                )
        for i, record in bad:
            for event in record["ops"]:
                if event["status"] == "failed":
                    row["failures"].append({"attempt": i + 1, **event})
        failed_records = [r for _, r in bad]
        row["signals"] = {
            "server_error": sum(
                1
                for r in failed_records
                for s in r.get("signals", [])
                if s.get("kind") == "http"
                and isinstance(s.get("status"), int)
                and s["status"] >= 500
            ),
            "requestfailed": sum(
                1
                for r in failed_records
                for s in r.get("signals", [])
                if s.get("kind") == "requestfailed"
            ),
            "pageerror": sum(
                1
                for r in failed_records
                for s in r.get("signals", [])
                if s.get("kind") == "pageerror"
            ),
        }
        if fixture_expected:
            setup_events = sum(
                1 for r in records if r for event in r["signals"] if event.get("kind") == "setup"
            )
            cleanup_events = sum(
                1 for r in records if r for event in r["signals"] if event.get("kind") == "cleanup"
            )
            if setup_events == 0 and cleanup_events == 0:
                row["cleanup"] = "unknown"
            elif row["created"] == row["cleaned"] and row["created"] > 0:
                row["cleanup"] = "verified"
            else:
                row["cleanup"] = "failed"
        if row["cleanup"] == "failed":
            row.update(status="blocked", reason="fixture")
        elif row["cleanup"] == "unknown" and fixture_expected and row["status"] == "passed":
            row.update(status="blocked", reason="fixture")
        elif row["created"] != row["cleaned"]:
            row.update(status="blocked", reason="fixture")
        rows.append(row)
    return rows


def wave(cases: list[Case], root: Path, name: str, options, timings: dict, repeat: int = 1):
    start = time.monotonic()
    (root / name).mkdir(parents=True, exist_ok=True)
    groups = partition(cases, options.shards or options.workers, timings)

    def execute(number, group):
        folder = f"{name}/shard-{number:03}"
        try:
            data = run_suite(
                [str(c.file) for c in group],
                root / folder,
                variant=options.variant,
                base_url=options.base_url,
                repeat=repeat,
                capture=options.capture,
                job_timeout=options.job_timeout,
                quiet=True,
                suite_root=options.workspace,
            )
            rows = inspect_group(
                group,
                data,
                folder,
                require_cleanup=bool(options.suite or options.base_url),
            )
            exits = data["exits"]
            problem = None
            if (
                len(exits) != repeat
                or any(x not in (0, 1) for x in exits)
                or (not data["ok"] and all(r["status"] == "passed" for r in rows))
            ):
                problem = "pytest session incomplete"
        except Exception as ex:
            rows = inspect_group(
                group,
                {"attempts": [], "exits": []},
                folder,
                require_cleanup=bool(options.suite or options.base_url),
            )
            exits = []
            problem = type(ex).__name__
        return {"folder": folder, "cases": rows, "exits": exits, "problem": problem}

    groups_done = []
    with ThreadPoolExecutor(max_workers=options.workers) as pool:
        futures = [pool.submit(execute, i, g) for i, g in enumerate(groups, 1)]
        for job in as_completed(futures):
            result = job.result()
            print(
                f"  {result['folder']} · {len(result['cases'])} cases · {result['exits']}",
                flush=True,
            )
            groups_done.append(result)
    groups_done.sort(key=lambda r: r["folder"])
    rows = [row for g in groups_done for row in g["cases"]]
    for row in rows:
        if row["ms"] > 0:
            timings[row["id"]] = row["ms"]
    problems = [g["folder"] for g in groups_done if g["problem"]]
    clean = not problems and len(rows) == len(cases) and all(r["status"] == "passed" for r in rows)
    payload = {
        "name": name,
        "seconds": round(time.monotonic() - start, 2),
        "groups": len(groups_done),
        "problems": problems,
        "ok": clean,
        "cases": rows,
    }
    save_json(root / name / "wave.json", payload)
    return payload


def read_timings(path: Path | None):
    if not path:
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("timings"), dict):
        raise ValueError("--history expects a previous maintenance.json")
    return data["timings"]
