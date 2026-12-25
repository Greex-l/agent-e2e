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
    author_cmd = commands.add_parser(
        "author", help="Generate and validate one Python/YAML case from criteria"
    )
    author_cmd.add_argument("criteria")
    author_cmd.add_argument("--out", type=Path, default=Path("cases"))
    author_cmd.add_argument("--db", type=Path)
    author_cmd.add_argument("--snapshot", type=Path)
    author_cmd.add_argument("--model", default=None)
    author_cmd.add_argument(
        "--verify", action="store_true", help="Run the generated case in Chromium"
    )
    author_cmd.add_argument(
        "--verify-retries",
        type=int,
        default=1,
        help="Bounded rewrite attempts after a verification failure (0-2)",
    )
    author_cmd.add_argument("--variant", choices=VARIANTS, default="base")
    fake_author = commands.add_parser(
        "author-fake", help="Author one case from a local Markdown or JSON requirement"
    )
    fake_author.add_argument("requirement", type=Path)
    fake_author.add_argument("--key")
    fake_author.add_argument("--out", type=Path, default=Path("cases"))
    fake_author.add_argument("--db", type=Path)
    fake_author.add_argument("--snapshot", type=Path)
    fake_author.add_argument("--model", default=None)
    fake_author.add_argument("--verify", action="store_true")
    fake_author.add_argument(
        "--verify-retries",
        type=int,
        default=1,
        help="Bounded rewrite attempts after a verification failure (0-2)",
    )
    fake_author.add_argument(
        "--writeback", type=Path, help="Record local requirement status JSON here"
    )
    fake_author.add_argument("--variant", choices=VARIANTS, default="base")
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
    triage = commands.add_parser("triage", help="Print a JSON review queue from a run")
    triage.add_argument("run", type=Path, help="Run or maintenance directory or its JSON file")
    index = commands.add_parser("index", help="Build a local Markdown knowledge index")
    index.add_argument("notes", type=Path, nargs="?")
    index.add_argument("--output", type=Path, default=Path(".agent-e2e/knowledge.npz"))
    index.add_argument("--embedding-url", help="OpenAI-compatible embeddings base URL")
    index.add_argument("--embedding-model", help="Embedding model name")
    search = commands.add_parser("search", help="Find cited passages for a coding agent")
    search.add_argument("query")
    search.add_argument("--db", type=Path)
    search.add_argument("--limit", type=int, default=3, choices=range(1, 11))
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
    maintain.add_argument("--proposer", type=Path, help="Trusted local Python repair adapter")
    maintain.add_argument("--ci-summary", type=Path, help="Write count-only JSON here")
    maintain.add_argument("--capture", action=argparse.BooleanOptionalAction, default=None)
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
    if args.action == "jenkins" and args.use_model and not args.start:
        parser.error("--use-model requires --start")
    if args.action == "jenkins" and not 1 <= args.deadline <= 86400:
        parser.error("Use a polling deadline between 1 and 86400 seconds")
    if args.action in {"author", "author-fake"} and not 0 <= args.verify_retries <= 2:
        parser.error("--verify-retries must be between 0 and 2")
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


def main(argv=None) -> int:
    args = parse_args(argv)
    try:
        if args.action == "explore":
            from .explorer import explore

            path = explore(args.url, args.out, args.session)
            print(f"Exploration transcript · {path}")
            return 0
        if args.action in {"author", "author-fake"}:
            from .author import author_with_verification
            from .providers import OpenAICompatible

            client, model = OpenAICompatible.from_env("generation")
            if args.model:
                model = args.model
            snapshot = args.snapshot.read_text(encoding="utf-8") if args.snapshot else ""
            requirement = None
            if args.action == "author-fake":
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
            py, yaml, evidence, verification, attempts = author_with_verification(
                criteria,
                args.out,
                client,
                model,
                snapshot,
                args.db,
                requirement=requirement,
                verify=verify,
                retries=args.verify_retries if args.verify else 0,
            )
            writeback = getattr(args, "writeback", None)
            if requirement is not None and writeback:
                from .requirements import LocalRequirementStatus

                if verification is None:
                    status = "authored"
                elif verification["ok"]:
                    status = "automated"
                else:
                    status = "failed"
                LocalRequirementStatus(writeback).record(
                    requirement,
                    status,
                    case_python=str(py),
                    case_yaml=str(yaml),
                    generation_attempts=attempts,
                    verified=bool(verification and verification["ok"]),
                )
            result = {
                "python": str(py),
                "yaml": str(yaml),
                "sources": len(evidence),
                "generation_attempts": attempts,
            }
            if verification is not None:
                result.update(verification)
                print(json.dumps(result, ensure_ascii=False))
                return 0 if result["ok"] else 1
            print(json.dumps(result, ensure_ascii=False))
            return 0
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
            from .retrieval import NOTES, Library

            root = args.notes or NOTES
            if bool(args.embedding_url) != bool(args.embedding_model):
                raise ValueError("--embedding-url and --embedding-model must be used together")
            if args.embedding_url:
                from .providers import OpenAICompatible
                from .remote_index import EmbeddingLibrary

                knowledge = EmbeddingLibrary.build(
                    root,
                    OpenAICompatible(
                        args.embedding_url,
                        os.getenv("AE_EMBEDDING_API_KEY", os.getenv("AE_API_KEY", "")),
                    ),
                    args.embedding_model,
                )
            else:
                knowledge = Library.build(root)
            knowledge.save(args.output)
            print(f"Indexed {len(knowledge.docs)} passages · {args.output}")
            return 0
        if args.action == "search":
            from .retrieval import library

            print(
                json.dumps(
                    library(args.db).search(args.query, args.limit), ensure_ascii=False, indent=2
                )
            )
            return 0
        if args.action == "maintain":
            from .maintenance import maintain

            return maintain(directory(args.out, "maintenance"), args)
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
            return 0 if benchmark(directory(args.out, "bench"), args.candidate) else 1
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
        print(f"\nReport · {out / 'index.html'}")
        return 0 if data["ok"] else 1
    except KeyboardInterrupt:
        return 130
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"agent-e2e: {exc}")
        return 2
