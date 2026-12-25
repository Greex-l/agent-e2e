"""Minimal Jenkins client for this repository's count-only build contract."""

import base64
import json
import os
import re
import time
from http.client import HTTPConnection, HTTPSConnection
from urllib.parse import urlencode, urlsplit

from .app import VARIANTS


class Jenkins:
    def __init__(self, origin: str, user: str, token: str, job: str):
        parsed = urlsplit(origin)
        if (
            not parsed.hostname
            or parsed.username is not None
            or parsed.query
            or parsed.fragment
            or (
                parsed.scheme != "https"
                and not (
                    parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "localhost", "::1"}
                )
            )
        ):
            raise ValueError("Use HTTPS or a loopback Jenkins endpoint")
        if not user or not token:
            raise ValueError("Jenkins account and token are required")
        self.origin = parsed
        self.prefix = parsed.path.rstrip("/")
        parts = job.split("/")
        if any(not re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*", p) for p in parts):
            raise ValueError("Expected a Jenkins folder/job path")
        self.job = self.prefix + "".join("/job/" + s for s in parts)
        self.authorization = "Basic " + base64.b64encode(f"{user}:{token}".encode()).decode()

    @classmethod
    def from_env(cls, job):
        return cls(
            os.getenv("AE_JENKINS_URL", ""),
            os.getenv("AE_JENKINS_USER", ""),
            os.getenv("AE_JENKINS_TOKEN", ""),
            job,
        )

    def call(self, path, params=None, timeout=20):
        transport = HTTPSConnection if self.origin.scheme == "https" else HTTPConnection
        client = transport(self.origin.hostname, self.origin.port, timeout=timeout)
        try:
            headers = {"Authorization": self.authorization, "Accept": "application/json"}
            if params is None:
                client.request("GET", path, headers=headers)
            else:
                headers["Content-Type"] = "application/x-www-form-urlencoded"
                client.request("POST", path, urlencode(params), headers)
            response = client.getresponse()
            if params is not None:
                location = urlsplit(response.getheader("Location", ""))
                match = re.fullmatch(
                    re.escape(self.prefix) + r"/queue/item/([0-9]+)/?", location.path
                )
                if response.status != 201 or not match:
                    raise ValueError(f"No Jenkins queue identifier (HTTP {response.status})")
                # The untrusted Location can contribute only a numeric queue ID.
                return int(match[1])
            if response.status != 200:
                raise ValueError(f"Jenkins returned HTTP {response.status}")
            body = response.read(1_000_001)
            if len(body) > 1_000_000:
                raise ValueError("Jenkins response exceeded limit")
            return json.loads(body)
        finally:
            client.close()

    def follow(
        self,
        *,
        build=None,
        variant="intermittent",
        workers=3,
        baskets=9,
        deadline=5400,
        interval=5,
        use_model=False,
    ):
        requested = build is None
        end = time.monotonic() + deadline

        def remaining():
            seconds = end - time.monotonic()
            if seconds <= 0:
                raise TimeoutError(
                    "Jenkins polling timed out. The remote job may still be running."
                )
            return seconds

        if build is None:
            if variant not in VARIANTS or not 1 <= workers <= 16 or not 0 <= baskets <= 100:
                raise ValueError("Unsupported Jenkins parameters")
            queue = self.call(
                self.job + "/buildWithParameters",
                {
                    "VARIANT": variant,
                    "WORKERS": workers,
                    "BASKETS": baskets,
                    "SHARDS": workers * 2,
                    "PROBE": 2,
                    "GOAL": 3,
                    "USE_MODEL": str(use_model).lower(),
                    "PREPARE": str(not use_model).lower(),
                },
                min(20, remaining()),
            )
            while True:
                payload = self.call(
                    f"{self.prefix}/queue/item/{queue}/api/json?tree=cancelled,executable[number]",
                    timeout=min(20, remaining()),
                )
                if payload.get("cancelled"):
                    raise ValueError("Jenkins cancelled this queue item")
                build = (payload.get("executable") or {}).get("number")
                if build is not None:
                    break
                time.sleep(min(interval, remaining()))
        if type(build) is not int or build < 1:
            raise ValueError("Expected a positive build number")
        path = f"{self.job}/{build}"
        while True:
            status = self.call(
                path + "/api/json?tree=building,result,number", timeout=min(20, remaining())
            )
            if status.get("number") != build:
                raise ValueError("Jenkins build identity changed")
            if not status.get("building") and status.get("result"):
                break
            time.sleep(min(interval, remaining()))
        summary = self.call(path + "/artifact/ci-summary.json", timeout=min(20, remaining()))
        report = evaluate(build, status["result"], summary)
        if requested and (
            summary.get("variant") != variant
            or summary.get("workers") != workers
            or summary["total"] != baskets + 3
            or summary["goal"] != 3
            or summary.get("proposer") != ("adapter" if use_model else "reference")
        ):
            raise ValueError("Build summary does not match queued parameters")
        return report


def evaluate(build, result, summary):
    """A successful transport never overrides missing or contradictory test results."""
    fields = (
        "total",
        "goal",
        "streak",
        "waves",
        "created",
        "cleaned",
        "issues",
        "repaired",
        "unstable",
    )
    if (
        not isinstance(summary, dict)
        or summary.get("schema") != 1
        or any(type(summary.get(k)) is not int or summary[k] < 0 for k in fields)
    ):
        raise ValueError("Invalid CI summary")
    ok = (
        result == "SUCCESS"
        and summary.get("status") == "verified"
        and summary["waves"] >= summary["streak"] >= summary["goal"] >= 1
        and summary["total"] > 0
        and summary.get("final") == {"passed": summary["total"]}
        and summary["created"] == summary["cleaned"]
        and summary["issues"] == summary["repaired"]
        and summary.get("cleanup_unknown", 0) == 0
        and summary.get("cleanup_failed", 0) == 0
    )
    return {
        "ok": ok,
        "build": build,
        "jenkins_success": result == "SUCCESS",
        **{k: summary[k] for k in fields},
    }
