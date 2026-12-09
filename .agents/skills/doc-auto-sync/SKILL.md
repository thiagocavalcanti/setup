---
name: doc-auto-sync
description: "OKF v0.3 native documentation auto-sync, freshness, and conformance skill. Provides zero-dependency scripts to initialize OKF bundles, migrate v1 tracked_docs.json manifests, check code-driven and time-driven drift before commits, and install git/CI gates."
user-invocable: true
author: Thiago Cavalcanti
metadata:
  hermes:
    tags: [docs, okf, git, sync, automation, tokens]
    category: productivity
---

# Documentation Auto-Sync (OKF v0.3 Native)

This skill keeps repository documentation synchronized with codebase changes using the **Open Knowledge Format (OKF) v0.3** standard while minimizing LLM token usage via deterministic local checks.

## Core Principles

- Store sync metadata directly in each Markdown document's YAML frontmatter (`type`, `sources`, `generated`, `verified`, `stale_after`, and `x-doc-sync-patterns`) instead of a central JSON manifest.
- Keep operational instructions (`AGENTS.md`, `CLAUDE.md`) separate from domain knowledge (OKF bundles under `docs/` or `knowledge/`).
- Preserve all unknown YAML frontmatter keys when updating documents.
- Never fabricate `verified` entries as `human:<id>`.
When an AI agent updates a document, update `generated.by` and `generated.at` (RFC 3339 UTC) and record the change in `log.md`.

## Step 1: Initialize (New Projects) or Migrate (v1 Projects)

### Option A: Migrate an Existing v1 Project (`tracked_docs.json`)

If `.agents/skills/doc-auto-sync/tracked_docs.json` exists, upgrade the repository to OKF v0.3 using the migration script.

First preview the migration plan without modifying files:

```bash
python3 .agents/skills/doc-auto-sync/scripts/migrate_v1_to_okf.py --dry-run --json
```

Then run the migration:

```bash
python3 .agents/skills/doc-auto-sync/scripts/migrate_v1_to_okf.py
```

By default, the migrator merges v1 patterns into OKF frontmatter, strips noisy `"*"` catch-all patterns, generates `index.md` and `log.md`, archives `tracked_docs.json` to `tracked_docs.v1.bak.json`, and validates conformance.
Pass `--split-topics` if you want monolithic multi-heading v1 files split into atomic OKF concept files.
If the report lists files under `needs_patterns`, populate their `x-doc-sync-patterns` with concrete globs (for example `["src/auth/**"]`).

### Option B: Initialize a New OKF v0.3 Bundle

Run the non-interactive initializer to scaffold OKF frontmatter, `index.md`, and `log.md`:

```bash
python3 .agents/skills/doc-auto-sync/scripts/init_doc_tracking.py --non-interactive --dir docs
```

Refine any empty `x-doc-sync-patterns` lists with specific code glob patterns (supporting `**` and `!negation`) or add local file entries under `sources`.

## Step 2: Pre-Commit Documentation Sync (Continuous)

Before drafting **any** Git commit, run the deterministic sync evaluator:

```bash
python3 .agents/skills/doc-auto-sync/scripts/check_doc_sync.py --json
```

### Decision Tree Based on Output

- **If `stale_concepts` is non-empty**:
  1. Read ONLY the affected OKF concept files listed in `stale_concepts`.
  2. Update their Markdown content so it accurately reflects the staged code changes.
  3. Update `generated.by` (for example `agent:antigravity/doc-auto-sync`) and `generated.at` (RFC 3339 UTC, for example `2026-12-08T21:00:00Z`).
  4. Append a concise newest-first bullet to the bundle's `log.md` under `## YYYY-MM-DD`.
  5. Stage the updated concept file(s) and `log.md`, then re-run `check_doc_sync.py --strict` to confirm zero failures.
- **If `expired_concepts` is non-empty (`stale_after` passed)**:
  1. Verify the concept against the current codebase.
  2. Update content if needed, refresh `generated.at`, and extend `stale_after` to a future RFC 3339 UTC timestamp.
- **If `conformance_issues` has errors or `index.md` warnings**:
  1. Fix missing `type`, malformed RFC 3339 UTC timestamps, or broken relative Markdown links.
  2. Run `python3 .agents/skills/doc-auto-sync/scripts/init_doc_tracking.py --sync-index --dir docs` if new concepts are missing from `index.md`.
- **If `untracked_docs` is non-empty**:
  1. Add OKF frontmatter (`type` + `x-doc-sync-patterns`) to new domain documentation files and register them in `index.md`.
- **If `legacy_manifest_path` is reported**:
  1. Recommend running `migrate_v1_to_okf.py` to upgrade from v1 to OKF v0.3.
- **If `has_failures` is `false`**:
  1. Skip documentation edits completely to save tokens and proceed straight to commit.

## Step 3: Optional Deterministic Enforcement (Hooks & CI)

To enforce documentation sync automatically without relying on prompt memory, install the Git pre-commit hook and/or GitHub Actions workflow:

```bash
python3 .agents/skills/doc-auto-sync/scripts/install_hook.py --git-hook --github-action
```
