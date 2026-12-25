# Environment and data layer

[简体中文](environment.zh-CN.md) · [Architecture](architecture.md) · [Conventions and provenance](conventions.md) · [CI and unattended maintenance](ci.md) · [Quick start](../README.md)

This note describes the private enterprise environment layer that informed Agent
E2E. It is a design reference without private URLs, identifiers, accounts,
profiles, credentials or measurements. The public repository ships a loopback
shop and one owned basket fixture instead.

## Why the public demo is synthetic

The private system ran against shared, slow, stateful enterprise environments
that required VPN access, test tenants, organization accounts, device profiles
and authentication services. None of that can be published or reproduced by an
external reader. The public repository keeps the same split between API-owned
data and UI-owned assertions, but replaces the environment with a loopback shop
and deterministic variants so the complete workflow runs without credentials.

## Profiles and isolation

- Profiles live in the main repository while API code lives in a separate
  submodule. Selecting an API checkout must not switch the profile directory.
- A profile name combines an environment and a feature, for example
  `<env>/<feature>_jobN`. The `_jobN` suffix is a CI shard marker and does not
  silently change the local profile. Missing combinations fall back to the
  feature default.
- The profile environment variable must be set before collection or import of
  API modules: legacy modules read it at import time. One process serves one
  profile; CI shards and concurrent authors run in separate processes.
- Parallel authoring uses one named Playwright CLI session per case and keeps
  profile and tenant state per feature. Cleanup must close only the named
  session; global close or kill commands would terminate another author's
  session.

## API owns data, UI owns assertions

Setup and cleanup belong to API flows; observable outcomes stay in browser
assertions. An API response never replaces a required UI check.

- Create synthetic data with a unique run identifier.
- Register cleanup immediately after the first resource is created and delete
  only resources owned by the test.
- Verify cleanup explicitly, including after partial setup failure.
- Order API setup before browser login so the browser does not wait on data
  preparation while the login session times out.
- Use environment-appropriate timeouts. Slow environments need longer
  navigation and assertion budgets; reusing a short demo timeout manufactures
  timeouts that a classifier may mistake for locator drift.
- Compute planned times in the device timezone, not the runner machine clock.
  A local machine in `+08:00` can pass while a UTC CI pod fails.
- Feature notes can mark fault-tolerance branches as mandatory even when the
  exploration session did not see them, because one session observes only one
  environment state (already connected, new terms page, language difference).

## Controlled archaeology of legacy suites

Existing automation is not blindly rewritten, nor is its UI architecture kept:

1. Reuse the current feature `api_setup.py` when it already provides the data
   preparation.
2. Otherwise inspect only the legacy suite's setup and teardown phases to
   identify API flows and clients.
3. Never copy legacy UI steps, Page Objects or UI Flow classes.

This keeps the data-preparation knowledge while isolating the UI architecture
debt. The public repository has no legacy framework to inspect; the rule is
documented here because it shaped the layer boundary.

## Infrastructure hardening

Real environments exposed failure modes that the public demo does not need:

- Underlying HTTP clients without a default timeout could hang indefinitely, so
  requests were wrapped with a bounded default timeout.
- A single token service could become a single point of failure; authentication
  fell back to a direct identity-provider password grant and filled
  realm-specific organization tokens and tenant headers.
- Legacy polling loops were patched around, not by editing a submodule, so
  organization creation did not spin after a failed state.
- Credentials stay in the process environment or an approved secret store,
  never in commands, source, plans, reports or model context.

## Public mapping

| Private capability | Public implementation | Status |
| --- | --- | --- |
| Profiles, tenants and CI shard markers | Loopback shop and explicit `--base-url` targets | Not shipped |
| Authentication and token fallback | No login system; synthetic local origin | Not shipped |
| API-owned data preparation | `api.seed_basket`: UUID-owned PUT, DELETE and GET 404 check | Simplified |
| UI assertions cannot be replaced by API responses | Scenario fixtures plus browser assertions | Retained |
| Fixture ordering, slow-environment timeouts and device timezone | Synthetic defaults; documented here | Private design |
| Legacy data-layer archaeology | No legacy suite included | Private design |
| `DataFactory` extension contract | Reserved protocol in `requirements.py` | Contract only |

A private integration can implement the reserved `DataFactory` contract and a
profile resolver behind its own configuration. Keep synthetic tests passing
through the same AST, YAML, browser and cleanup checks before pointing it at an
authorized environment.
