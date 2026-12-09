# doc-auto-sync

[![skills.sh](https://skills.sh/b/thiagocavalcanti/skill-doc-auto-sync)](https://skills.sh/thiagocavalcanti/skill-doc-auto-sync)
![License](https://img.shields.io/badge/license-MIT-blue.svg)
![OKF v0.3](https://img.shields.io/badge/OKF-v0.3-blue.svg)
![Zero Dependencies](https://img.shields.io/badge/python-stdlib%20only-green.svg)

> **Token-optimized, OKF v0.3 native documentation sync and conformance checker for AI coding agents.**

`doc-auto-sync` bridges the gap between your codebase and the **Open Knowledge Format (OKF) v0.3**.
While OKF standardizes how domain knowledge is structured (`type`, `sources`, `generated`, `verified`, `stale_after`, `index.md`, `log.md`), `doc-auto-sync` adds deterministic, zero-token code-to-docs drift detection on every commit and pull request.

---

## Quick Start

### Installation

Install this skill into any repository using the skills CLI:

```bash
npx -y skills@latest add thiagocavalcanti/skill-doc-auto-sync
```

This installs the skill and zero-dependency Python 3.10+ scripts into `.agents/skills/doc-auto-sync/`.

---

## What Changed in v2 (OKF v0.3 Native)

- **No central JSON merge conflicts**: Sync patterns move from `tracked_docs.json` directly into each document's YAML frontmatter via the OKF v0.3 namespaced extension `x-doc-sync-patterns` (plus automatic reading of local code paths in OKF `sources`).
- **Provenance and trust tiers instead of manual counters**: Manual `version: 1 -> 2` bumps are replaced by standard OKF `generated`, `verified`, `stale_after`, and `log.md`.
- **Two-axis staleness detection**: Catches both **code-driven drift** (`git diff` matching globs/sources) and **time-driven drift** (`stale_after` expiration).
- **Built-in OKF v0.3 conformance checks**: Validates YAML frontmatter, required `type`, RFC 3339 UTC timestamps, relative Markdown links, and `index.md` coverage.
- **Smart already-synced detection**: If a doc is already modified in the current staged or PR diff, it is marked as synced instead of looping false positives.
- **Cross-platform and CI-ready**: Zero third-party Python dependencies, POSIX path normalization (fixes Windows backslash mismatches), real `**` and `!negation` glob matching, `--strict` exit codes, `--json` output, and `--base <ref>` PR checks.
- **One-command v1 upgrade**: Includes `migrate_v1_to_okf.py` to upgrade existing `tracked_docs.json` projects safely.

---

## OKF v0.3 Document Example

Each concept file inside your documentation bundle (for example `docs/auth.md`) looks like this:

```markdown
---
type: Architecture
title: Authentication Flow
description: OAuth2 login and session validation architecture.
tags: [auth, security]
status: stable
stale_after: 2027-03-01T00:00:00Z
sources:
  - id: session-handler
    resource: src/auth/session.py
generated:
  by: agent:antigravity/doc-auto-sync
  at: 2026-12-08T21:00:00Z
verified:
  - by: human:thiago
    at: 2026-12-08T21:15:00Z
x-doc-sync-patterns:
  - "src/auth/**"
  - "config/oauth.yaml"
  - "!src/auth/tests/**"
---

# Authentication Flow

Details about the login flow, linking to related concepts such as [Session Policy](session-policy.md).
```

---

## Usage

### 1. Initialize a New Project

Run the initializer (supports both interactive mode and `--non-interactive` for AI agents):

```bash
python3 .agents/skills/doc-auto-sync/scripts/init_doc_tracking.py --non-interactive --dir docs
```

Useful options:

- `--dir docs`: Target OKF bundle directory (default: `docs`).
- `--all-repo`: Scan Markdown files across the entire repository.
- `--stale-days 90`: Populate `stale_after` 90 days in the future.
- `--sync-index`: Regenerate `index.md` without modifying concept files.
- `--dry-run` / `--json`: Preview or consume structured output.

### 2. Upgrade an Existing v1 Project (`tracked_docs.json` -> OKF v0.3)

If your repository already uses v1 `.agents/skills/doc-auto-sync/tracked_docs.json`, preview the upgrade first:

```bash
python3 .agents/skills/doc-auto-sync/scripts/migrate_v1_to_okf.py --dry-run
```

Then execute the migration:

```bash
python3 .agents/skills/doc-auto-sync/scripts/migrate_v1_to_okf.py
```

What the migration script does:

1. Normalizes Windows backslashes and merges v1 topic `match_patterns` into each document's OKF v0.3 frontmatter (`x-doc-sync-patterns`).
2. Strips noisy v1 `"*"` catch-all patterns by default (override with `--keep-catchall`) and attempts to infer grounded local code paths from the Markdown body.
3. Preserves any existing YAML frontmatter keys and records v1 provenance under `x-doc-sync-migrated-from`.
4. Generates/updates `index.md` (`okf_version: "0.3"`) and appends a migration entry to `log.md`.
5. Archives `tracked_docs.json` to `tracked_docs.v1.bak.json` (or use `--keep-manifest` / `--delete-manifest`).
6. Runs a post-migration OKF v0.3 conformance self-check automatically.

Optional flags:

- `--split-topics`: Split multi-heading v1 files into separate atomic OKF concept files inside `--bundle-dir`.
- `--skip-readme`: Leave root `README.md` untouched if you do not want YAML frontmatter rendered on GitHub's repository homepage.
- `--stale-days 90`: Set an initial `stale_after` review deadline on migrated concepts.

### 3. Check Documentation Sync and Conformance

Before creating a commit:

```bash
python3 .agents/skills/doc-auto-sync/scripts/check_doc_sync.py
```

For AI agents (compact JSON output) or CI gates (non-zero exit code on failures):

```bash
# Agent-friendly structured output
python3 .agents/skills/doc-auto-sync/scripts/check_doc_sync.py --json

# Pre-commit / strict gate
python3 .agents/skills/doc-auto-sync/scripts/check_doc_sync.py --strict

# Pull request diff against main branch
python3 .agents/skills/doc-auto-sync/scripts/check_doc_sync.py --base origin/main --strict

# Scheduled freshness (stale_after) and OKF conformance audit
python3 .agents/skills/doc-auto-sync/scripts/check_doc_sync.py --all --strict
```

### 4. Enforce Automatically via Git Hook and GitHub Actions

Install a guarded Git `pre-commit` hook (preserves any existing hooks) and/or a GitHub Actions workflow:

```bash
python3 .agents/skills/doc-auto-sync/scripts/install_hook.py --git-hook --github-action
```

Remove the Git hook cleanly at any time:

```bash
python3 .agents/skills/doc-auto-sync/scripts/install_hook.py --uninstall-git-hook
```

---

## How It Fits with Modern AI Documentation Standards

| Layer | Standard / File | Role |
| :--- | :--- | :--- |
| **Workspace Operations** | `AGENTS.md` / `CLAUDE.md` | Build commands, coding rules, and agent behavior in the repo. |
| **Domain Knowledge** | **OKF v0.3 Bundle** (`docs/`) | Structured, cross-linked architectural and domain concepts. |
| **Public Web Discovery** | `llms.txt` | Entry point for external crawlers and web-reading LLMs. |
| **Sync & Conformance** | **`doc-auto-sync`** | Deterministic pre-commit/CI engine keeping OKF bundles fresh with code changes. |

Operational files (`AGENTS.md`, `CLAUDE.md`, `CHANGELOG.md`, `LICENSE.md`, `SKILL.md`, and hidden directories like `.agents/`) are automatically excluded from untracked documentation alerts.

---

## Token and Cost Savings

Instead of forcing an AI agent to read every documentation file before each commit, `check_doc_sync.py` evaluates `git diff` against OKF frontmatter patterns locally in milliseconds for **zero LLM tokens**.
Only when code changes actually intersect a concept's `x-doc-sync-patterns` or `sources` does the agent read and update that single atomic concept file.

---

## Development and Testing

Run the zero-dependency unit and end-to-end test suite:

```bash
python3 -m unittest discover -s tests -v
```

---

## Contributing

Contributions, issues, and feature requests are welcome.
Feel free to open an issue or pull request on [GitHub](https://github.com/thiagocavalcanti/skill-doc-auto-sync/issues).

## License

Distributed under the MIT License.
