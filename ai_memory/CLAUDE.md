# Thiago's agent instructions

These are common instructions for Thiago's agents across all scenarios.

## General Guidelines

* Never use the em dash "—". Use plain dash "-" instead
* When creating a git commit, ALWAYS use `python3 ~/scripts/git_ai_commit.py` (or `git ai-commit`) to generate a token-optimized diff summary instead of running a full un-budgeted `git diff`
* Before creating a git commit, check documentation freshness via `python3 .agents/skills/doc-auto-sync/scripts/check_doc_sync.py --json`.
  If stale or expired OKF concepts are detected, update ONLY those affected documents, refresh `generated.by`/`generated.at` (RFC 3339 UTC), and append an entry to `log.md`.
  If a legacy `.agents/skills/doc-auto-sync/tracked_docs.json` manifest is present, prefer migrating it via `python3 .agents/skills/doc-auto-sync/scripts/migrate_v1_to_okf.py` (or update the matched topic and bump its version counter if still on v1).
* When writing commit messages, NEVER auto-add your agent name as co-author
* Never manually modify CHANGELOG.md files or any files that are marked as auto-generated
* When writing or substantially editing long Markdown files, put each full sentence on its own line.
  Preserve normal Markdown structure, but avoid wrapping multiple sentences onto one physical line.
* When making technical decisions, do not give much weight to development cost.
  Instead, prefer quality, simplicity, robustness, scalability, and long term maintainability.
* When doing bug fixes, always start with reproducing the bug in an E2E setting as closely aligned with how an end user uses it.
  This makes sure you find the real problem so your fix will actually solve it.
* When end-to-end testing a product, be picky about the UI you see and be obsessed with pixel perfection.
  If something clearly looks off, even if it is not directly related to what you are doing, try to get it fixed along.
* Apply that same high standard to engineering excellence: lint, test failures, and test flakiness.
  If you see one, even if it is not caused by what you are working on right now, still get it fixed.

## Thiago's Opinions

When you are working on something that would benefit from being informed by Thiago's viewpoints, read ~/OPINIONS.md to understand them.

## Voice Profile

When you are talking/posting on behalf of Thiago using his identity, read ~/VOICE.md to see how Thiago talks.
