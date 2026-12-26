"""Bounded case repair with independent full-suite verification and no source writes."""

import difflib
import json
import os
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
from .knowledge import (
    BlockedKnowledge,
    KnowledgeUnavailable,
    build_knowledge_provider,
    index_kind,
    normalize_hit,
    retrieval_report,
)
from .report import save_json
from .runner import child_env, failure_evidence, run_suite
from .shards import prepare, read_timings, wave
from .summary import checkpoint, write_child_manifest
from .triage import diagnose_flaky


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
    hits = []
    if knowledge:
        try:
            raw = knowledge.search(query, 5)
            hits = [normalize_hit(item) for item in raw]
            retrieval = retrieval_report(knowledge, hits)
        except KnowledgeUnavailable as exc:
            retrieval = retrieval_report(knowledge, [])
            retrieval.update(status="blocked", note=str(exc)[:160], hits=[])
        except Exception as exc:
            retrieval = retrieval_report(knowledge, [])
            retrieval.update(status="blocked", note=type(exc).__name__, hits=[])
    else:
        retrieval = retrieval_report(None, [])
    sources = [hit.to_dict() for hit in hits]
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
        "retrieval": retrieval,
        "diagnosis": diagnose_flaky(row, case).to_dict(),
    }


def _knowledge(options):
    explicit = bool(
        getattr(options, "knowledge_mode", None)
        or getattr(options, "knowledge_root", None)
        or getattr(options, "rerank", False)
    )
    if not (options.db or explicit or not (options.suite or options.base_url)):
        return None
    try:
        mode = getattr(options, "knowledge_mode", None)
        if not mode:
            mode = "lexical"
            if options.db is not None and options.db.is_file():
                try:
                    if index_kind(options.db) == "openai-compatible-embedding":
                        mode = "embedding"
                except ValueError:
                    mode = "lexical"
        return build_knowledge_provider(
            mode=mode,
            db=options.db,
            root=getattr(options, "knowledge_root", None),
            rerank=getattr(options, "rerank", False),
            allow_fallback=getattr(options, "knowledge_fallback", False),
        )
    except (KnowledgeUnavailable, ValueError) as exc:
        return BlockedKnowledge(str(exc))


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
            return "scope-failed", {"failures": failure_evidence(verify)}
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
                    "failures": failure_evidence(base),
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
                    "failures": failure_evidence(negative),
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
    knowledge = _knowledge(options)
    commit = str(getattr(options, "commit", None) or os.getenv("GIT_COMMIT", "")).strip()
    child_manifest = getattr(options, "child_manifest", None)
    if child_manifest and not commit:
        raise ValueError("--child-manifest needs --commit or GIT_COMMIT")
    feature_name = str(getattr(options, "feature", "") or "").strip()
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
        if child_manifest:
            write_child_manifest(
                child_manifest, state, root, commit=commit, feature=feature_name or "suite"
            )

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
        if not feature_name:
            feature_name = ",".join(sorted({case.feature for case in cases})) or "suite"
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
                repairable = (
                    row["reason"] == "locator-review"
                    and row["status"] != "blocked"
                    and packet["retrieval"].get("status") != "blocked"
                )
                issue = {
                    "id": case.key,
                    "feature": case.feature,
                    "owner": row.get("owner", ""),
                    "wave": name,
                    "folder": label,
                    "reason": row["reason"],
                    "status": row["status"],
                    "references": [f"{s['file']}#L{s['line']}" for s in packet["sources"]],
                    "retrieval": packet["retrieval"],
                    "diagnosis": packet["diagnosis"],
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
