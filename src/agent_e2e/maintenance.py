"""Bounded case repair with independent full-suite verification and no source writes."""

import difflib
import json
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from .bench import matches
from .evidence import load_plan
from .guard import verdict
from .report import save_json
from .retrieval import library
from .runner import child_env, run_suite
from .shards import prepare, read_timings, wave
from .summary import checkpoint


def diagnosis(row, case, root, knowledge):
    event = row["failures"][0] if row["failures"] else {}
    query = " ".join(
        [
            row["reason"],
            event.get("error", ""),
            event.get("label", ""),
            event.get("kind", ""),
            event.get("step", ""),
            case.title,
        ]
    )
    sources = knowledge.search(query) if knowledge else []
    outline = []
    if event.get("after_dom"):
        dom = root / row["folder"] / f"attempt-{event['attempt']:02}" / event["after_dom"]
        if dom.is_file():
            outline = json.loads(dom.read_text(encoding="utf-8"))
    return {
        "case": case.key,
        "category": row["reason"],
        "history": row["history"],
        "plan": load_plan(case.file.with_suffix(".yaml")),
        "failures": row["failures"],
        "outline": outline,
        "sources": sources,
    }


def suggest(options, packet, source, cycle):
    """Return only an edit proposal. A trusted local adapter can call a coding agent."""
    if options.proposer:
        try:
            result = subprocess.run(
                [sys.executable, str(options.proposer.resolve())],
                input=json.dumps({**packet, "source": source, "round": cycle}),
                text=True,
                encoding="utf-8",
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                env=child_env(),
                check=True,
                timeout=options.job_timeout,
            )
            proposal = json.loads(result.stdout)
            if not isinstance(proposal, dict) or proposal.get("decision") != "repair":
                return None
            return proposal.get("candidate")
        except (subprocess.SubprocessError, ValueError, OSError) as exc:
            raise RuntimeError("Local proposal failed") from exc
    # Offline example only. Match the actual failed action and a unique control.
    if options.suite or options.base_url or packet["case"] != "PRINT-01":
        return None
    buttons = [
        e
        for e in packet["outline"]
        if e["tag"] == "button" and e["text"] == "Add print" and e["testid"] == "buy-print"
    ]
    previous = 'page.get_by_role("button", name="Add to basket")'
    if (
        len(buttons) == 1
        and source.count(previous) == 1
        and packet["failures"][0]["label"] == "Add one print"
    ):
        return source.replace(previous, 'page.get_by_test_id("buy-print")')
    return None


def _failure_details(data):
    details = []
    for attempt in data.get("attempts", []):
        for record in attempt.get("cases", []):
            for op in record.get("ops", []):
                if op.get("status") != "failed":
                    continue
                item = {
                    "operation": op.get("id"),
                    "step": op.get("step"),
                    "kind": op.get("kind"),
                    "label": op.get("label"),
                    "source": op.get("source"),
                    "error": op.get("error"),
                }
                for key in ("expected", "actual"):
                    if key in op:
                        item[key] = op[key]
                details.append(item)
    return details[:10]


def check_edit(options, root, name, case, candidate, original, suite_root):
    if not isinstance(candidate, str) or not candidate or candidate == original:
        return "no-proposal", {}
    decision = verdict(original, candidate)
    if not decision["allowed"]:
        return "guard-blocked", {"reason": decision["reason"]}
    accepted = False
    case.file.write_text(candidate, encoding="utf-8")
    try:
        verify = run_suite(
            [str(case.file)],
            root / name / "scope",
            variant=options.variant,
            base_url=options.base_url,
            capture=options.capture,
            job_timeout=options.job_timeout,
            quiet=True,
            suite_root=suite_root,
        )
        if not verify["ok"]:
            return "scope-failed", {"failures": _failure_details(verify)}
        if not options.suite and not options.base_url and case.key == "PRINT-01":
            base = run_suite(
                [str(case.file)],
                root / name / "base",
                quiet=True,
                job_timeout=options.job_timeout,
                suite_root=suite_root,
            )
            if not base["ok"]:
                return "control-failed", {
                    "control": "base",
                    "failures": _failure_details(base),
                }
            negative = run_suite(
                [str(case.file)],
                root / name / "bug",
                variant="bug",
                suite_root=suite_root,
                quiet=True,
                job_timeout=options.job_timeout,
            )
            if not matches(negative, "regression", 1):
                return "control-failed", {
                    "control": "negative",
                    "failures": _failure_details(negative),
                }
        rel = case.file.relative_to(suite_root).as_posix()
        diff = difflib.unified_diff(
            original.splitlines(keepends=True),
            candidate.splitlines(keepends=True),
            fromfile="a/" + rel,
            tofile="b/" + rel,
        )
        (root / name / "change.diff").write_text("".join(diff), encoding="utf-8")
        accepted = True
        return "verified", {}
    finally:
        if not accepted:
            case.file.write_text(original, encoding="utf-8")


def verify_edit(options, root, name, case, candidate, original, suite_root):
    return check_edit(options, root, name, case, candidate, original, suite_root)[0]


def repair_case(options, root, case, label, packet, used):
    """Each worker sees the same frozen wave. Only the coordinator can promote a change."""
    results = []
    budget = options.rounds if options.proposer else 1
    with TemporaryDirectory(prefix="case-candidate-") as temp:
        sandbox = Path(temp)
        shutil.copytree(
            options.workspace,
            sandbox,
            dirs_exist_ok=True,
            ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"),
        )
        isolated = replace(case, file=sandbox / case.file.relative_to(options.workspace))
        original = isolated.file.read_text(encoding="utf-8")
        for n in range(used + 1, budget + 1):
            folder = f"{label}/candidate-{n:02}"
            try:
                candidate = suggest(options, packet, original, n)
            except RuntimeError:
                outcome, detail = "adapter-failed", {}
            else:
                outcome, detail = check_edit(
                    options, root, folder, isolated, candidate, original, sandbox
                )
            results.append({"folder": folder, "result": outcome})
            if outcome == "verified":
                return results, candidate
            if outcome in ("no-proposal", "guard-blocked", "adapter-failed"):
                break
            packet = {
                **packet,
                "previous_outcome": outcome,
                "previous_candidate": candidate,
                "previous_failures": detail.get("failures", []),
            }
            if detail.get("control"):
                packet["previous_control"] = detail["control"]
    return results, None


def maintain(root: Path, options):
    start = time.monotonic()
    knowledge = (
        library(options.db) if options.db or not (options.suite or options.base_url) else None
    )
    state = {
        "demo": not (options.base_url or options.suite),
        "proposer": "adapter"
        if options.proposer
        else ("review" if options.suite or options.base_url or not options.rounds else "reference"),
        "schema": 1,
        "status": "running",
        "goal": options.streak,
        "streak": 0,
        "workers": options.workers,
        "repair_workers": options.repair_workers,
        "variant": "custom" if options.base_url else options.variant,
        "waves": [],
        "issues": [],
        "timings": read_timings(options.history),
    }

    def save():
        state["seconds"] = round(time.monotonic() - start, 2)
        checkpoint(root, state, options.ci_summary)

    def stop(reason):
        state["status"] = reason
        save()
        print(f"{reason} · {root / 'index.html'}", flush=True)
        return 0 if reason == "verified" else 1

    with TemporaryDirectory(prefix="case-lab-") as tmp:
        workspace = Path(tmp)
        options.workspace = workspace
        cases = prepare(options.suite, workspace, options.baskets)
        by_id = {c.key: c for c in cases}
        state["total"] = len(cases)
        save()
        # A passing probe counts as one complete wave, even when it repeated.
        # Every repair invalidates the streak. An unresolved issue never disappears.
        repairs = 0
        attempts = {}
        for number in range(1, (options.rounds + 1) * options.streak + 2):
            name = f"wave-{number:02}"
            print(f"{name} · {len(cases)} cases · concurrency {options.workers}", flush=True)
            batch = wave(
                cases, root, name, options, state["timings"], options.probe if number == 1 else 1
            )
            state["waves"].append(batch)
            state["streak"] = state["streak"] + 1 if batch["ok"] else 0
            save()
            if batch["ok"]:
                if state["streak"] >= options.streak:
                    return stop("verified")
                continue

            repairs += 1
            pending = []
            for row in batch["cases"]:
                if row["status"] == "passed":
                    continue
                case = by_id[row["id"]]
                label = f"review-{len(state['issues']) + 1:04}"
                packet = diagnosis(row, case, root, knowledge)
                folder = root / label
                folder.mkdir()
                save_json(folder / "brief.json", packet)
                repairable = row["reason"] == "locator-review" and row["status"] != "blocked"
                issue = {
                    "id": case.key,
                    "feature": case.feature,
                    "wave": name,
                    "folder": label,
                    "reason": row["reason"],
                    "status": row["status"],
                    "references": [f"{s['file']}#L{s['line']}" for s in packet["sources"]],
                    "result": "review" if repairable else "suspended",
                    "attempts": [],
                }
                state["issues"].append(issue)
                pending.append((case, issue, packet, repairable))
            save()
            if repairs > options.rounds or batch["problems"] or not pending:
                return stop("blocked")
            repairable = [item for item in pending if item[3]]
            if not repairable:
                return stop("blocked")
            patches = {}
            with ThreadPoolExecutor(max_workers=options.repair_workers) as pool:
                jobs = {
                    pool.submit(
                        repair_case,
                        options,
                        root,
                        case,
                        issue["folder"],
                        packet,
                        attempts.get(case.key, 0),
                    ): (case, issue)
                    for case, issue, packet, _ in repairable
                }
                for job in as_completed(jobs):
                    case, issue = jobs[job]
                    try:
                        results, candidate = job.result()
                    except (OSError, ValueError, KeyError, TypeError):
                        issue["result"] = "check-failed"
                    else:
                        attempts[case.key] = attempts.get(case.key, 0) + len(results)
                        issue["attempts"] = results
                        issue["result"] = results[-1]["result"] if results else "exhausted"
                        if candidate is not None:
                            patches[case.file] = candidate
                    save()
            for file, candidate in patches.items():
                file.write_text(candidate, encoding="utf-8")
            if any(issue["result"] != "verified" for _, issue, _, _ in repairable):
                return stop("blocked")

    return stop("blocked")
