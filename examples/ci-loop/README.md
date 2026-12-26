# Local CI loop example

Synthetic child reports and manifests for `agent-e2e ci-loop`. All data is
synthetic and contains no credentials or internal URLs.

```sh
# Initial parent is UNSTABLE: one retry-then-passed locator case is queued.
agent-e2e ci-loop --collect-root examples/ci-loop/initial --out artifacts/ci-loop

# A suspended resolution blocks the release even if the case is known.
agent-e2e ci-loop --collect-root examples/ci-loop/initial \
  --resolutions examples/ci-loop/suspended.json --out artifacts/ci-loop-suspended

# A verified resolution needs attempts=1, reruns=0 and a clean full regression.
agent-e2e ci-loop --collect-root examples/ci-loop/initial \
  --resolutions examples/ci-loop/resolutions.json \
  --after-collect-root examples/ci-loop/after \
  --expected-commit demo1234 --out artifacts/ci-loop-verified
```

Expected statuses: `queued`, `blocked` and `verified`. The command validates
child manifests and counts with `aggregate`, derives the maintenance queue, and
requires a clean post-maintenance parent run before it can verify. It does not
execute browser tests or edit files; local browser verification and repairs
remain in `maintain` and `run`.
