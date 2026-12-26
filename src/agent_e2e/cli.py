import argparse
import json
import os
import shutil
from pathlib import Path
from threading import Event
from urllib.parse import urlsplit

from .app import VARIANTS, storefront
from .bench import ORDER, benchmark
from .guard import compare
from .report import publish_latest
from .runner import directory, run_suite


def parse_args(argv=None):
    parser = argparse.ArgumentParser(prog="agent-e2e", description="Agent-authored browser tests")
    commands = parser.add_subparsers(dest="action", required=True)
    serve = commands.add_parser("serve", help="Serve the local print shop for exploration")
    serve.add_argument("--port", type=int, default=4173)
    serve.add_argument("--variant", choices=VARIANTS, default="base")
    explore = commands.add_parser(
        "explore", help="Open a page and capture a Playwright CLI snapshot"
    )
    explore.add_argument("url", help="Authorized HTTP(S) origin")
    explore.add_argument("--out", type=Path, default=Path("artifacts/explore"))
    explore.add_argument("--session", default="agent-e2e")
    explore_agent = commands.add_parser(
        "explore-agent", help="Run the offline exploration agent against a manifest"
    )
    explore_agent.add_argument("manifest", type=Path, help="Folder with manifest.json")
    explore_agent.add_argument("--out", type=Path, default=Path("artifacts/explore-agent"))
    explore_agent.add_argument(
        "--portal", action="store_true", help="Start the synthetic loopback portal and sign in"
    )
    explore_agent.add_argument("--headed", action="store_true")
    explore_agent.add_argument(
        "--resume", action="store_true", help="Resume an incomplete local exploration checkpoint"
    )
    explore_agent.add_argument("--max-steps", type=int, default=30)
    explore_agent.add_argument(
        "--model-provider",
        choices=["deterministic", "openai"],
        default="deterministic",
        help="Exploration policy; openai reads AE_EXPLORATION_URL and AE_EXPLORATION_MODEL",
    )
    author_cmd = commands.add_parser(
        "author", help="Generate and validate Python/YAML cases from criteria"
    )
    author_cmd.add_argument("criteria")
    fake_author = commands.add_parser(
        "author-local",
        aliases=["author-fake"],
        help="Author cases from a local Markdown or JSON requirement",
    )
    fake_author.add_argument("requirement", type=Path)
    fake_author.add_argument("--key")
    fake_author.add_argument(
        "--writeback", type=Path, help="Record local requirement status JSON here"
    )
    for cmd in (author_cmd, fake_author):
        cmd.add_argument("--out", type=Path, default=Path("cases"))
        cmd.add_argument("--db", type=Path)
        cmd.add_argument(
            "--knowledge-mode",
            choices=["lexical", "embedding", "hybrid"],
            help="Retrieval route; defaults to embedding for embedding indexes, else lexical",
        )
        cmd.add_argument("--knowledge-root", type=Path, help="Markdown or hybrid corpus root")
        cmd.add_argument("--rerank", action="store_true", help="Enable the configured reranker")
        cmd.add_argument(
            "--knowledge-fallback",
            action="store_true",
            help="Mark a lexical fallback instead of blocking when a remote route fails",
        )
        cmd.add_argument("--snapshot", type=Path)
        cmd.add_argument(
            "--handoff",
            type=Path,
            help="Validated explore-agent output directory used as snapshot input",
        )
        cmd.add_argument(
            "--cli-source",
            type=Path,
            help="Archive raw exploration artifacts under <dir>/cli_source/<KEY>/",
        )
        cmd.add_argument("--model", default=None)
        cmd.add_argument("--verify", action="store_true", help="Run the generated case in Chromium")
        cmd.add_argument(
            "--verify-retries",
            type=int,
            default=1,
            help="Bounded rewrite attempts after a verification failure (0-2)",
        )
        cmd.add_argument("--variant", choices=VARIANTS, default="base")
    seed = commands.add_parser("seed", help="Copy the original test and plan into a new folder")
    seed.add_argument("folder", type=Path)
    run = commands.add_parser("run", help="Run tests and build a portable evidence report")
    run.add_argument("targets", nargs="*", help="pytest files, directories or node IDs")
    target = run.add_mutually_exclusive_group()
    target.add_argument("--variant", choices=VARIANTS, default="base")
    target.add_argument("--base-url", help="Target an authorized app instead of the local demo")
    run.add_argument("--headed", action="store_true")
    run.add_argument("--timeout", type=int, help="Playwright timeout in ms")
    run.add_argument("--repeat", type=int, default=1, help="Independent attempts, all must pass")
    run.add_argument(
        "--capture",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Include screenshots, DOM outlines and values (default only on demo)",
    )
    guard = commands.add_parser(
        "guard", help="Review a Python change against the locator-only policy"
    )
    guard.add_argument("original", type=Path)
    guard.add_argument("candidate", type=Path)
    bench = commands.add_parser("bench", help="Exercise a repair and a real price regression")
    bench.add_argument("--candidate", type=Path, help="Your repaired copy of test_offer.py")
    for cmd in [run, bench]:
        cmd.add_argument("--out", type=Path, default=Path("artifacts"), help="Parent directory")
        cmd.add_argument(
            "--keep",
            type=int,
            default=5,
            help="Keep the newest N reports and update <out>/latest (1-100)",
        )
    triage = commands.add_parser("triage", help="Print a JSON review queue from a run")
    triage.add_argument("run", type=Path, help="Run or maintenance directory or its JSON file")
    index = commands.add_parser("index", help="Build a local Markdown knowledge index")
    index.add_argument("notes", type=Path, nargs="?")
    index.add_argument("--output", type=Path, default=Path(".agent-e2e/knowledge.npz"))
    index.add_argument("--embedding-url", help="OpenAI-compatible embeddings base URL")
    index.add_argument("--embedding-model", help="Embedding model name")
    index.add_argument(
        "--embedding",
        action="store_true",
        help="Use AE_EMBEDDING_URL and AE_EMBEDDING_MODEL from the environment",
    )
    index.add_argument("--batch-size", type=int, default=32, help="Embedding batch size (1-256)")
    index.add_argument(
        "--check",
        action="store_true",
        help="Check whether the index matches the corpus and embedding model",
    )
    search = commands.add_parser("search", help="Find cited passages for a coding agent")
    search.add_argument("query")
    search.add_argument("--db", type=Path)
    search.add_argument("--knowledge-mode", choices=["lexical", "embedding", "hybrid"])
    search.add_argument("--knowledge-root", type=Path)
    search.add_argument("--rerank", action="store_true", help="Enable the configured reranker")
    search.add_argument(
        "--knowledge-fallback",
        action="store_true",
        help="Mark a lexical fallback instead of blocking when a remote route fails",
    )
    search.add_argument("--limit", type=int, default=3, choices=range(1, 11))
    hybrid_search = commands.add_parser(
        "hybrid-search", help="Search the synthetic corpus with the hybrid demo route"
    )
    hybrid_search.add_argument("query")
    hybrid_search.add_argument("--k", type=int, default=5, help="Result limit (1-10)")
    hybrid_search.add_argument("--rerank", action="store_true", help="Enable local reranker")
    hybrid_search.add_argument("--no-cql", action="store_true", help="Disable the live route")
    hybrid_eval = commands.add_parser(
        "hybrid-eval", help="Run the hybrid retrieval ablation and write a report"
    )
    hybrid_eval.add_argument("--out", type=Path, default=Path("artifacts/hybrid-eval"))
    retrieval_eval = commands.add_parser(
        "retrieval-eval", help="Evaluate a knowledge provider against a golden query set"
    )
    retrieval_eval.add_argument("--queries", type=Path, help="JSON golden query set")
    retrieval_eval.add_argument("--out", type=Path, default=Path("artifacts/retrieval-eval"))
    retrieval_eval.add_argument("--db", type=Path)
    retrieval_eval.add_argument(
        "--knowledge-mode", choices=["lexical", "embedding", "hybrid"], default="hybrid"
    )
    retrieval_eval.add_argument("--knowledge-root", type=Path)
    retrieval_eval.add_argument("--rerank", action="store_true")
    retrieval_eval.add_argument("--knowledge-fallback", action="store_true")
    retrieval_eval.add_argument("--limit", type=int, default=5, choices=range(1, 21))
    retrieval_eval.add_argument("--min-hit-at-k", type=float, default=0.0)
    retrieval_eval.add_argument("--min-mrr", type=float, default=0.0)
    retrieval_eval.add_argument("--max-blocked", type=int, default=0)
    aggregate = commands.add_parser(
        "aggregate", help="Merge run or maintenance reports into one offline report"
    )
    aggregate.add_argument("reports", nargs="*", type=Path, help="Run or maintenance folders")
    aggregate.add_argument(
        "--collect-root", type=Path, help="Parent folder with one report per child folder"
    )
    aggregate.add_argument("--out", type=Path, default=Path("artifacts/aggregate"))
    aggregate.add_argument(
        "--label", action="append", default=[], help="Display label per report, in order"
    )
    aggregate.add_argument(
        "--require-manifests",
        action="store_true",
        help="Require a child-manifest.json for every child report",
    )
    aggregate.add_argument(
        "--expected-commit",
        help="Require every child manifest to pin this commit",
    )
    maintain = commands.add_parser(
        "maintain", help="Shard tests, triage and verify bounded repairs"
    )
    origin = maintain.add_mutually_exclusive_group()
    origin.add_argument("--variant", choices=VARIANTS, default="drift")
    origin.add_argument("--base-url")
    maintain.add_argument(
        "--suite", type=Path, help="Trusted case directory (defaults to the shop)"
    )
    maintain.add_argument("--out", type=Path, default=Path("artifacts"))
    maintain.add_argument(
        "--keep",
        type=int,
        default=5,
        help="Keep the newest N reports and update <out>/latest (1-100)",
    )
    maintain.add_argument(
        "--workers", type=int, default=3, help="Concurrent browser processes (1-16)"
    )
    maintain.add_argument(
        "--repair-workers",
        type=int,
        default=1,
        help="Isolated concurrent candidate checks (1-8, up to workers)",
    )
    maintain.add_argument("--shards", type=int, help="Independent batches, defaults to workers")
    maintain.add_argument("--baskets", type=int, help="Distinct API-seeded scenarios (0-100)")
    maintain.add_argument("--streak", type=int, default=3, help="Consecutive clean waves required")
    maintain.add_argument("--probe", type=int, default=2, help="Attempts in the initial wave")
    maintain.add_argument("--rounds", type=int, default=3, help="Repair limit, 0 is inspect only")
    maintain.add_argument("--job-timeout", type=int, default=300)
    maintain.add_argument(
        "--history", type=Path, help="Previous maintenance.json for load balancing"
    )
    maintain.add_argument("--db", type=Path, help="Local knowledge index for triage")
    maintain.add_argument("--knowledge-mode", choices=["lexical", "embedding", "hybrid"])
    maintain.add_argument("--knowledge-root", type=Path, help="Markdown or hybrid corpus root")
    maintain.add_argument("--rerank", action="store_true", help="Enable the configured reranker")
    maintain.add_argument(
        "--knowledge-fallback",
        action="store_true",
        help="Mark a lexical fallback instead of blocking when a remote route fails",
    )
    maintain.add_argument("--proposer", type=Path, help="Trusted local Python repair adapter")
    maintain.add_argument("--ci-summary", type=Path, help="Write count-only JSON here")
    maintain.add_argument(
        "--child-manifest",
        type=Path,
        help="Write the count-only child manifest for parent aggregation",
    )
    maintain.add_argument(
        "--commit",
        help="Pinned commit for the child manifest; defaults to GIT_COMMIT",
    )
    maintain.add_argument(
        "--feature",
        help="Child feature label; defaults to the suite feature names",
    )
    maintain.add_argument("--capture", action=argparse.BooleanOptionalAction, default=None)
    ci_loop = commands.add_parser(
        "ci-loop", help="Validate local CI child reports and drive a maintenance gate"
    )
    ci_loop.add_argument(
        "--collect-root",
        type=Path,
        required=True,
        help="Parent folder with child reports and child-manifest.json files",
    )
    ci_loop.add_argument(
        "--after-collect-root",
        type=Path,
        help="Post-maintenance child report folder used as the full regression gate",
    )
    ci_loop.add_argument("--resolutions", type=Path, help="Local verify resolutions JSON")
    ci_loop.add_argument(
        "--expected-commit", help="Require every child manifest to pin this commit"
    )
    ci_loop.add_argument("--out", type=Path, default=Path("artifacts/ci-loop"))
    mcp_server = commands.add_parser(
        "mcp-server", help="Serve read-only report and knowledge tools over MCP stdio"
    )
    mcp_server.add_argument(
        "--report",
        type=Path,
        required=True,
        help="Run or maintenance report folder or JSON file",
    )
    mcp_server.add_argument("--db", type=Path, help="Local knowledge index for search_knowledge")
    mcp_server.add_argument(
        "--knowledge-mode", choices=["lexical", "embedding", "hybrid"], default="lexical"
    )
    mcp_server.add_argument("--knowledge-root", type=Path, help="Markdown or hybrid corpus root")
    mcp_server.add_argument("--rerank", action="store_true", help="Enable the configured reranker")
    mcp_server.add_argument(
        "--knowledge-fallback",
        action="store_true",
        help="Mark a lexical fallback instead of blocking when a remote route fails",
    )
    jenkins = commands.add_parser("jenkins", help="Follow a build or explicitly queue a new one")
    jenkins.add_argument("--job", required=True, help="Folder/job name, relative to Jenkins")
    mode = jenkins.add_mutually_exclusive_group(required=True)
    mode.add_argument("--start", action="store_true", help="Submit a new build")
    mode.add_argument("--build", type=int, help="Read an existing build without starting one")
    jenkins.add_argument("--deadline", type=int, default=5400, help="Polling deadline in seconds")
    jenkins.add_argument("--variant", choices=VARIANTS, default="intermittent")
    jenkins.add_argument("--workers", type=int, default=3)
    jenkins.add_argument(
        "--use-model",
        action="store_true",
        help="Queue with a preconfigured local model on the Jenkins agent",
    )
    jenkins.add_argument("--baskets", type=int, default=9)
    args = parser.parse_args(argv)
    if args.action == "explore-agent" and not 1 <= args.max_steps <= 200:
        parser.error("--max-steps must be between 1 and 200")
    if args.action == "explore-agent" and args.portal and args.resume:
        parser.error("--resume needs a stable manifest origin; --portal starts a new origin")
    if args.action in {"run", "bench", "maintain"} and not 1 <= args.keep <= 100:
        parser.error("--keep must be between 1 and 100")
    if args.action == "hybrid-search" and not 1 <= args.k <= 10:
        parser.error("--k must be between 1 and 10")
    if args.action == "jenkins" and args.use_model and not args.start:
        parser.error("--use-model requires --start")
    if args.action == "jenkins" and not 1 <= args.deadline <= 86400:
        parser.error("Use a polling deadline between 1 and 86400 seconds")
    if (
        args.action in {"author", "author-local", "author-fake"}
        and not 0 <= args.verify_retries <= 2
    ):
        parser.error("--verify-retries must be between 0 and 2")
    if args.action in {"author", "author-local", "author-fake"} and args.handoff and args.snapshot:
        parser.error("Use either --snapshot or --handoff, not both")
    if args.action == "index":
        if args.embedding and (args.embedding_url or args.embedding_model):
            parser.error("Use either --embedding or explicit --embedding-url/--embedding-model")
        if args.check and args.embedding_url:
            parser.error("--check does not need --embedding-url")
        if (
            not args.check
            and not args.embedding
            and bool(args.embedding_url) != bool(args.embedding_model)
        ):
            parser.error("--embedding-url and --embedding-model must be used together")
        if not 1 <= args.batch_size <= 256:
            parser.error("--batch-size must be between 1 and 256")
    if args.action == "maintain":
        if args.base_url is not None and not args.suite:
            parser.error("Provide --suite when using --base-url")
        if args.baskets is None:
            args.baskets = 0 if args.suite else 3
        if args.suite and args.baskets:
            parser.error("--baskets is for the built-in shop only")
        if args.proposer and not args.proposer.is_file():
            parser.error("--proposer must name a local Python adapter file")
        for key, lo, hi in [
            ("workers", 1, 16),
            ("shards", 1, 512),
            ("repair_workers", 1, min(args.workers, 8)),
            ("streak", 1, 10),
            ("probe", 1, 5),
            ("rounds", 0, 3),
            ("baskets", 0, 100),
            ("job_timeout", 1, 7200),
        ]:
            value = getattr(args, key)
            if value is not None and not lo <= value <= hi:
                parser.error(f"{key} must be between {lo} and {hi}")
    if args.action in ("run", "maintain"):
        if args.action == "run" and (
            not 1 <= args.repeat <= 25 or (args.timeout is not None and args.timeout <= 0)
        ):
            parser.error("Use 1–25 attempts and a positive timeout")
        if args.base_url is not None:
            try:
                url = urlsplit(args.base_url)
                _ = url.port
            except ValueError:
                parser.error("Invalid origin")
            if (
                (args.action == "run" and not args.targets)
                or url.scheme not in ("http", "https")
                or not url.hostname
                or url.username is not None
                or url.query
                or url.fragment
            ):
                parser.error(
                    "--base-url needs explicit tests and an HTTP(S) URL without credentials, query or fragment"
                )
    return args


def _knowledge_from_args(args):
    from .knowledge import build_knowledge_provider, index_kind

    mode = getattr(args, "knowledge_mode", None)
    db = getattr(args, "db", None)
    if not mode:
        mode = "lexical"
        if db is not None and db.is_file():
            try:
                if index_kind(db) == "openai-compatible-embedding":
                    mode = "embedding"
            except ValueError:
                mode = "lexical"
    return build_knowledge_provider(
        mode=mode,
        db=db,
        root=getattr(args, "knowledge_root", None),
        rerank=getattr(args, "rerank", False),
        allow_fallback=getattr(args, "knowledge_fallback", False),
    )


def main(argv=None) -> int:
    args = parse_args(argv)
    try:
        if args.action == "explore":
            from .explorer import explore

            path = explore(args.url, args.out, args.session)
            print(f"Exploration transcript · {path}")
            return 0
        if args.action == "explore-agent":
            from .explore_agent import DeterministicModel, load_context, run_exploration
            from .portal import portal, resolve_profile

            manifest_dir = args.manifest.parent if args.manifest.is_file() else args.manifest
            ctx = load_context(manifest_dir)
            if args.model_provider == "openai":
                from .explore_agent import OpenAICompatibleExplorationModel

                model = OpenAICompatibleExplorationModel.from_env()
            else:
                model = DeterministicModel(actions=8 if ctx.case_yaml_path else 4)
            if args.portal:
                hint = ctx.profile or resolve_profile(None, ctx.feature).name
                with portal(hint) as site:
                    state = run_exploration(
                        manifest_dir,
                        args.out,
                        model=model,
                        origin=site.origin,
                        credentials=site.account,
                        headless=not args.headed,
                        max_steps=args.max_steps,
                        resume=args.resume,
                    )
            else:
                if ctx.origin is None:
                    raise ValueError("Set origin in manifest.json or use --portal")
                state = run_exploration(
                    manifest_dir,
                    args.out,
                    model=model,
                    headless=not args.headed,
                    max_steps=args.max_steps,
                    resume=args.resume,
                )
            handoff_valid = False
            if state.get("finish_reason") == "done":
                from .explore_agent.handoff import validate_handoff

                validate_handoff(args.out, ctx.case_id)
                handoff_valid = True
            result = {
                "status": state.get("finish_reason"),
                "login_ok": state.get("login_ok"),
                "steps": state.get("step_count"),
                "model_provider": args.model_provider,
                "handoff_valid": handoff_valid,
                "report": str(args.out / "report.md"),
                "cli_source": str(args.out / "cli_source" / ctx.case_id / "cli_generated.md"),
                "trace": str(args.out / "trace.jsonl"),
            }
            print(json.dumps(result, ensure_ascii=False))
            return 0 if state.get("finish_reason") == "done" else 2
        if args.action in {"author", "author-local", "author-fake"}:
            from .archive import CliSourceArchive
            from .author import author_requirement, author_with_verification
            from .knowledge import retrieval_report, summarize_hit
            from .providers import OpenAICompatible

            client, model = OpenAICompatible.from_env("generation")
            if args.model:
                model = args.model
            knowledge = _knowledge_from_args(args)
            handoff = None
            snapshot = ""
            snapshot_source = ""
            snapshot_artifact = "exploration.json"
            if args.handoff:
                from .explore_agent.handoff import validate_handoff

                handoff = validate_handoff(args.handoff)
                snapshot = handoff["snapshot"]
                snapshot_source = "cli_generated.md"
                snapshot_artifact = "handoff-cli_generated.md"
            elif args.snapshot:
                snapshot = args.snapshot.read_text(encoding="utf-8")
                snapshot_source = args.snapshot.name
            requirement = None
            if args.action in {"author-local", "author-fake"}:
                from .requirements import FakeRequirementProvider

                requirement = FakeRequirementProvider(args.requirement).get(args.key)
                criteria = requirement.acceptance_criteria
            else:
                criteria = args.criteria
            verify = None
            if args.verify:

                def verify_case(path):
                    return run_suite(
                        [str(path)],
                        directory(args.out, "author-verification"),
                        variant=args.variant,
                        capture=False,
                    )

                verify = verify_case
            retries = args.verify_retries if args.verify else 0
            if requirement is not None:
                results = author_requirement(
                    requirement,
                    args.out,
                    client,
                    model,
                    snapshot,
                    args.db,
                    knowledge=knowledge,
                    verify=verify,
                    retries=retries,
                )
            else:
                py, yaml, evidence, verification, attempts = author_with_verification(
                    criteria,
                    args.out,
                    client,
                    model,
                    snapshot,
                    args.db,
                    knowledge=knowledge,
                    verify=verify,
                    retries=retries,
                )
                results = [
                    {
                        "step_index": None,
                        "step": None,
                        "python": py,
                        "yaml": yaml,
                        "sources": len(evidence),
                        "citations": [summarize_hit(hit) for hit in evidence],
                        "retrieval": retrieval_report(knowledge, evidence),
                        "generation_attempts": attempts,
                        "verification": verification,
                        "verified": bool(verification and verification["ok"]),
                    }
                ]
            if args.cli_source:
                key = requirement.key if requirement is not None else None
                if key is None:
                    from .evidence import load_plan

                    key = load_plan(results[0]["yaml"])["id"]
                archive = CliSourceArchive(args.cli_source, key)
                if snapshot:
                    archive.append_artifact(snapshot_artifact, snapshot, source=snapshot_source)
                else:
                    archive.append_note("Authoring run recorded no exploration snapshot.")
            writeback = getattr(args, "writeback", None)
            if requirement is not None and writeback:
                from .requirements import LocalRequirementStatus

                has_verification = any(r["verification"] is not None for r in results)
                verified_steps = [r["step"] for r in results if r["verified"] and r["step"]]
                manual_steps = (
                    [r["step"] for r in results if not r["verified"] and r["step"]]
                    if requirement.test_steps
                    else []
                )
                if not has_verification:
                    status = "authored"
                    if requirement.test_steps:
                        manual_steps = list(requirement.test_steps)
                elif requirement.test_steps:
                    if all(r["verified"] for r in results):
                        status = "automated"
                    elif any(r["verified"] for r in results):
                        status = "partial"
                    else:
                        status = "failed"
                else:
                    status = "automated" if results[0]["verified"] else "failed"
                details = {
                    "cases": [
                        {
                            "python": str(r["python"]),
                            "yaml": str(r["yaml"]),
                            "step_index": r["step_index"],
                            "verified": r["verified"],
                        }
                        for r in results
                    ],
                    "generation_attempts": sum(r["generation_attempts"] for r in results),
                    "verified": has_verification and all(r["verified"] for r in results),
                    "automated_steps": verified_steps,
                    "manual_steps": manual_steps,
                }
                if len(results) == 1:
                    details["case_python"] = str(results[0]["python"])
                    details["case_yaml"] = str(results[0]["yaml"])
                LocalRequirementStatus(writeback).record(requirement, status, **details)
            verified_run = any(r["verification"] is not None for r in results)
            ok = all(r["verified"] for r in results) if verified_run else True
            result = {
                "cases": [
                    {
                        "python": str(r["python"]),
                        "yaml": str(r["yaml"]),
                        "step_index": r["step_index"],
                        "verified": r["verified"],
                        "sources": r["sources"],
                        "citations": r.get("citations", []),
                        "retrieval": r.get("retrieval"),
                        "generation_attempts": r["generation_attempts"],
                    }
                    for r in results
                ],
                "sources": sum(r["sources"] for r in results),
                "generation_attempts": sum(r["generation_attempts"] for r in results),
                "ok": ok,
            }
            if len(results) == 1:
                result.update(
                    python=str(results[0]["python"]),
                    yaml=str(results[0]["yaml"]),
                    retrieval=results[0].get("retrieval"),
                    citations=results[0].get("citations", []),
                )
                if results[0]["verification"] is not None:
                    result.update(results[0]["verification"])
            print(json.dumps(result, ensure_ascii=False))
            return 0 if ok else 1
        if args.action == "jenkins":
            from .jenkins import Jenkins

            result = Jenkins.from_env(args.job).follow(
                build=args.build,
                variant=args.variant,
                workers=args.workers,
                baskets=args.baskets,
                deadline=args.deadline,
                use_model=args.use_model,
            )
            print(json.dumps(result, indent=2))
            return 0 if result["ok"] else 1
        if args.action == "index":
            from .retrieval import NOTES, Library, index_status, manifest_path

            root = args.notes or NOTES
            if args.check:
                check_model = args.embedding_model
                if args.embedding:
                    check_model = os.getenv("AE_EMBEDDING_MODEL") or None
                status = index_status(args.output, root, check_model)
                print(json.dumps(status, ensure_ascii=False, indent=2))
                return 0 if status["fresh"] else 1
            if args.embedding_url:
                from .providers import OpenAICompatible
                from .remote_index import EmbeddingLibrary

                client = OpenAICompatible(
                    args.embedding_url,
                    os.getenv("AE_EMBEDDING_API_KEY", os.getenv("AE_API_KEY", "")),
                )
                model = args.embedding_model
            elif args.embedding:
                from .providers import OpenAICompatible
                from .remote_index import EmbeddingLibrary

                client, model = OpenAICompatible.from_env("embedding")
            else:
                client = None
                model = None
            if client is not None:
                checkpoint = args.output.with_name(args.output.name + ".partial.npz")
                knowledge = EmbeddingLibrary.build(
                    root,
                    client,
                    model,
                    args.batch_size,
                    existing=args.output,
                    checkpoint=checkpoint,
                )
                knowledge.save(args.output)
                checkpoint.unlink(missing_ok=True)
                manifest_path(checkpoint).unlink(missing_ok=True)
                stats = knowledge.manifest
                print(
                    f"Indexed {len(knowledge.docs)} passages · {args.output} "
                    f"· embedded {stats.get('embedded_chunks', 0)} "
                    f"· reused {stats.get('reused_chunks', 0)}"
                )
            else:
                knowledge = Library.build(root)
                knowledge.save(args.output)
                print(f"Indexed {len(knowledge.docs)} passages · {args.output}")
            return 0
        if args.action == "search":
            provider = _knowledge_from_args(args)
            hits = provider.search(args.query, args.limit)
            print(
                json.dumps(
                    [hit.to_dict() for hit in hits],
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 0
        if args.action == "hybrid-search":
            from .hybrid import HybridIndex

            results, meta = HybridIndex.build().search(
                args.query, args.k, rerank=args.rerank, no_cql=args.no_cql
            )
            print(
                json.dumps(
                    {"query": args.query, "meta": meta, "results": results},
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 0
        if args.action == "hybrid-eval":
            from .hybrid import evaluate, write_eval

            report = evaluate()
            paths = write_eval(report, args.out)
            print(f"Hybrid evaluation · {paths['markdown']}")
            for name, row in report["variants"].items():
                print(
                    f"{name} · top1={row['top1']} hit@3={row['hit_at_3']} "
                    f"mrr={row['mrr']} fresh={row['fresh_page_found']}"
                )
            return 0
        if args.action == "retrieval-eval":
            from .evaluation import evaluate_provider, load_queries, quality_gate, write_report

            provider = _knowledge_from_args(args)
            report = evaluate_provider(provider, load_queries(args.queries), args.limit)
            gate = quality_gate(
                report,
                min_hit_at_k=args.min_hit_at_k,
                min_mrr=args.min_mrr,
                max_blocked=args.max_blocked,
            )
            paths = write_report(report, gate, args.out)
            print(
                f"Retrieval evaluation · {paths['markdown']} · "
                f"{'PASS' if gate['ok'] else 'BLOCKED'}"
            )
            print(
                f"top1={report['metrics']['top1']} hit@k={report['metrics']['hit_at_k']} "
                f"mrr={report['metrics']['mrr']} blocked={report['metrics']['blocked']}"
            )
            return 0 if gate["ok"] else 1
        if args.action == "aggregate":
            from .aggregate import aggregate, collect_reports

            reports = list(args.reports)
            if args.collect_root:
                reports.extend(collect_reports(args.collect_root))
            if not reports:
                raise ValueError("Provide report folders or --collect-root")
            result = aggregate(
                reports,
                args.out,
                args.label,
                expected_commit=args.expected_commit,
                require_manifests=args.require_manifests,
            )
            print(f"Aggregate · {result['status']['build_result']} · {result['paths']['html']}")
            return 0 if result["status"]["build_result"] == "SUCCESS" else 1
        if args.action == "maintain":
            from .maintenance import maintain

            root = directory(args.out, "maintenance")
            code = maintain(root, args)
            publish_latest(root, "maintenance", args.keep)
            return code
        if args.action == "ci-loop":
            from .ci_loop import run_ci_loop

            result = run_ci_loop(
                args.collect_root,
                args.out,
                expected_commit=args.expected_commit,
                resolutions=args.resolutions,
                after_collect_root=args.after_collect_root,
            )
            print(f"CI loop · {result['status']} · {args.out / 'report.md'}")
            return 0 if result["status"] == "verified" else 1
        if args.action == "mcp-server":
            from .mcp_server import run_stdio

            return run_stdio(
                report=args.report,
                db=args.db,
                knowledge_root=args.knowledge_root,
                knowledge_mode=args.knowledge_mode,
                rerank=args.rerank,
                allow_fallback=args.knowledge_fallback,
            )
        if args.action == "serve":
            with storefront(args.variant, args.port) as url:
                print(f"Fieldwork · {args.variant} · {url} (Ctrl+C to stop)", flush=True)
                Event().wait()
        if args.action == "seed":
            args.folder.mkdir(parents=True)
            for file in [ORDER, ORDER.with_suffix(".yaml")]:
                shutil.copy(file, args.folder)
            print(args.folder.resolve())
            return 0
        if args.action == "guard":
            result = compare(args.original, args.candidate)
            print(json.dumps(result))
            return 0 if result["allowed"] else 1
        if args.action == "bench":
            root = directory(args.out, "bench")
            ok = benchmark(root, args.candidate)
            publish_latest(root, "bench", args.keep)
            return 0 if ok else 1
        if args.action == "triage":
            path = args.run
            if path.is_dir():
                path = path / (
                    "maintenance.json" if (path / "maintenance.json").is_file() else "run.json"
                )
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or data.get("schema") != 1:
                raise ValueError("Expected run.json schema 1")
            if "waves" in data and "issues" in data:
                ok = data["status"] == "verified"
                print(
                    json.dumps(
                        {
                            "ok": ok,
                            "summary": data["summary"],
                            "review": [i for i in data["issues"] if i["result"] != "verified"],
                            "resolved": [i for i in data["issues"] if i["result"] == "verified"],
                            "problems": [p for wave in data["waves"] for p in wave["problems"]],
                        },
                        ensure_ascii=False,
                        indent=2,
                    )
                )
                return 0 if ok else 1
            queue = [c for c in data["cases"] if c["status"] != "passed"]
            print(
                json.dumps(
                    {"ok": data["ok"], "exits": data["exits"], "review": queue},
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 0 if data["ok"] else 1
        out = directory(args.out, "run")
        data = run_suite(
            args.targets,
            out,
            variant=args.variant,
            base_url=args.base_url,
            repeat=args.repeat,
            capture=args.capture,
            headed=args.headed,
            timeout=args.timeout,
        )
        publish_latest(out, "run", args.keep)
        print(f"\nReport · {out / 'index.html'}")
        return 0 if data["ok"] else 1
    except KeyboardInterrupt:
        return 130
    except (OSError, ValueError, KeyError, TypeError, RuntimeError) as exc:
        print(f"agent-e2e: {exc}")
        return 2
