#!/usr/bin/env python3
"""Comprehensive unit and real-Git E2E test suite for doc-auto-sync v2 (OKF v0.3)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import doc_sync_core as core  # noqa: E402
import install_hook  # noqa: E402


def _git_bin() -> str:
    """Resolve git executable cleanly across POSIX and Windows environments."""
    import shutil

    found = shutil.which("git")
    if found:
        return found
    win_default = Path(r"C:\Program Files\Git\cmd\git.exe")
    if win_default.exists():
        return str(win_default)
    return "git"


GIT_BIN = _git_bin()


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env.setdefault("GIT_AUTHOR_NAME", "Test User")
    env.setdefault("GIT_AUTHOR_EMAIL", "test@example.com")
    env.setdefault("GIT_COMMITTER_NAME", "Test User")
    env.setdefault("GIT_COMMITTER_EMAIL", "test@example.com")
    if GIT_BIN != "git":
        git_dir = str(Path(GIT_BIN).parent)
        env["PATH"] = git_dir + os.pathsep + env.get("PATH", "")
    return subprocess.run(
        [GIT_BIN, *args],
        cwd=str(repo),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        check=True,
    )


def _init_git_repo(repo: Path) -> None:
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Test User")
    _git(repo, "config", "user.email", "test@example.com")


def _run_script(script_name: str, args: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    if GIT_BIN != "git":
        git_dir = str(Path(GIT_BIN).parent)
        env["PATH"] = git_dir + os.pathsep + env.get("PATH", "")
    return subprocess.run(
        [sys.executable, str(SCRIPTS_DIR / script_name), *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
    )


class TestCoreUnit(unittest.TestCase):
    """Unit tests for globbing, YAML frontmatter, RFC 3339, trust tiers, and links."""

    def test_glob_matching_and_negation(self) -> None:
        self.assertTrue(core.match_glob("src/auth/login.py", "src/auth/**"))
        self.assertTrue(core.match_glob("src/auth/oauth/google.py", "src/auth/**"))
        self.assertFalse(core.match_glob("src/billing/login.py", "src/auth/**"))
        # Must NOT match substring accidentally (fixes v1 `pat in changed` bug)
        self.assertFalse(core.match_glob("src/rapid.py", "api"))
        # Windows backslash normalization
        self.assertTrue(core.match_glob(r"src\auth\login.py", "src/auth/**"))
        # Recursive middle **
        self.assertTrue(core.match_glob("a/b/c/test.py", "a/**/test.py"))
        self.assertTrue(core.match_glob("a/test.py", "a/**/test.py"))
        # Negation support
        pats = ["src/auth/**", "!src/auth/tests/**"]
        self.assertEqual(core.match_patterns("src/auth/session.py", pats), ["src/auth/**"])
        self.assertEqual(core.match_patterns("src/auth/tests/test_session.py", pats), [])

    def test_yaml_frontmatter_roundtrip_preserves_unknown_keys(self) -> None:
        raw = """---
type: Architecture
title: "Auth: OAuth2 Flow"
tags: [auth, security]
status: stable
stale_after: 2027-01-15T00:00:00Z
sources:
  - id: auth-session
    resource: src/auth/session.py
    last_modified: 2026-11-01T12:00:00Z
  - id: external-spec
    resource: https://oauth.net/2/
generated:
  by: agent:antigravity/2.0
  at: 2026-12-08T10:00:00Z
verified:
  - by: human:thiago
    at: 2026-12-08T11:00:00Z
x-doc-sync-patterns:
  - "src/auth/**"
  - "!src/auth/tests/**"
x-custom-owner: platform-team
---

# Auth Flow

Body paragraph here.
"""
        fm, body, errors = core.parse_frontmatter(raw)
        self.assertEqual(errors, [])
        self.assertIsNotNone(fm)
        assert fm is not None
        self.assertEqual(fm["type"], "Architecture")
        self.assertEqual(fm["title"], "Auth: OAuth2 Flow")
        self.assertEqual(fm["tags"], ["auth", "security"])
        self.assertEqual(fm["stale_after"], "2027-01-15T00:00:00Z")
        self.assertEqual(fm["x-custom-owner"], "platform-team")
        self.assertEqual(len(fm["sources"]), 2)
        self.assertEqual(fm["sources"][1]["resource"], "https://oauth.net/2/")
        self.assertIn("# Auth Flow", body)

        # Round-trip dump and re-parse
        dumped = core.dump_frontmatter(fm) + "\n" + body
        fm2, body2, errors2 = core.parse_frontmatter(dumped)
        self.assertEqual(errors2, [])
        self.assertEqual(fm2, fm)
        self.assertEqual(body2.strip(), body.strip())

    def test_trust_tier_derivation_okf_v03(self) -> None:
        # Human verified AFTER generated.at -> human-reviewed
        self.assertEqual(
            core.derive_trust_tier(
                {
                    "generated": {"by": "agent:bot/1.0", "at": "2026-12-01T10:00:00Z"},
                    "verified": [{"by": "human:thiago", "at": "2026-12-01T11:00:00Z"}],
                }
            ),
            "human-reviewed",
        )
        # Verification BEFORE latest edit no longer counts -> unverified
        self.assertEqual(
            core.derive_trust_tier(
                {
                    "generated": {"by": "agent:bot/1.0", "at": "2026-12-02T10:00:00Z"},
                    "verified": [{"by": "human:thiago", "at": "2026-12-01T11:00:00Z"}],
                }
            ),
            "unverified",
        )
        # Machine-only verification after edit -> machine-confirmed
        self.assertEqual(
            core.derive_trust_tier(
                {
                    "generated": {"by": "agent:bot/1.0", "at": "2026-12-02T10:00:00Z"},
                    "verified": [{"by": "process:ci-lint", "at": "2026-12-02T10:05:00Z"}],
                }
            ),
            "machine-confirmed",
        )

    def test_rfc3339_validation(self) -> None:
        self.assertTrue(core.is_valid_rfc3339_utc("2026-12-31T23:59:59Z"))
        self.assertTrue(core.is_valid_rfc3339_utc("2026-12-31T23:59:59-03:00"))
        # Bare dates are NOT valid RFC 3339 UTC timestamps in OKF v0.3
        self.assertFalse(core.is_valid_rfc3339_utc("2026-12-31"))
        self.assertFalse(core.is_valid_rfc3339_utc("2026-12-31T23:59:59"))

    def test_extract_relative_links_ignores_code_blocks_and_urls(self) -> None:
        md = """# Doc
See [Policy](policy.md#section) and [External](https://okf.md) and ![Img](img.png).
Inline `[Fake](fake.md)` should be ignored.

```markdown
[CodeBlockFake](does-not-exist.md)
```
"""
        self.assertEqual(core.extract_relative_md_links(md), ["policy.md"])

    def test_append_log_entry_newest_first_and_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log_path = Path(tmp) / "log.md"
            core.append_log_entry(log_path, "**Init**: Created bundle.", date_str="2026-12-01")
            core.append_log_entry(log_path, "**Update**: Updated auth.", date_str="2026-12-08")
            # Duplicate bullet should be ignored
            core.append_log_entry(log_path, "**Update**: Updated auth.", date_str="2026-12-08")

            text = log_path.read_text(encoding="utf-8")
            self.assertLess(text.index("## 2026-12-08"), text.index("## 2026-12-01"))
            self.assertEqual(text.count("**Update**: Updated auth."), 1)


class TestEndToEndWorkflows(unittest.TestCase):
    """Real-Git E2E tests covering init, check, migration, and hooks."""

    def test_e2e_init_and_sync_lifecycle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            _init_git_repo(repo)

            # Create source code and plain docs
            (repo / "src" / "auth").mkdir(parents=True)
            (repo / "src" / "auth" / "login.py").write_text("def login(): return True\n", encoding="utf-8")
            (repo / "src" / "auth" / "tests").mkdir(parents=True)
            (repo / "src" / "auth" / "tests" / "test_login.py").write_text("assert True\n", encoding="utf-8")

            (repo / "docs").mkdir()
            (repo / "docs" / "auth.md").write_text(
                "# Authentication\n\nHandled in `src/auth/login.py`.\n",
                encoding="utf-8",
            )
            (repo / "AGENTS.md").write_text("# Agents\n", encoding="utf-8")

            # 1. Non-interactive init infers grounded code pattern and creates index.md & log.md
            res_init = _run_script(
                "init_doc_tracking.py",
                ["--non-interactive", "--dir", "docs", "--stale-days", "60", "--json"],
                cwd=repo,
            )
            self.assertEqual(res_init.returncode, 0, res_init.stderr)
            init_data = json.loads(res_init.stdout)
            self.assertEqual(init_data["initialized_files"], ["docs/auth.md"])
            self.assertTrue((repo / "docs" / "index.md").exists())
            self.assertTrue((repo / "docs" / "log.md").exists())

            auth_doc = core.load_okf_document(repo / "docs" / "auth.md", repo)
            self.assertTrue(auth_doc.is_okf_concept)
            self.assertEqual(auth_doc.frontmatter["x-doc-sync-patterns"], ["src/auth/login.py"])  # type: ignore[index]

            # Update patterns to include negation for testing
            assert auth_doc.frontmatter is not None
            auth_doc.frontmatter["x-doc-sync-patterns"] = ["src/auth/**", "!src/auth/tests/**"]
            core.write_markdown_with_frontmatter(repo / "docs" / "auth.md", auth_doc.frontmatter, auth_doc.body)

            _git(repo, "add", ".")
            _git(repo, "commit", "-m", "initial")

            # 2. Modifying an excluded test file + AGENTS.md -> NOT stale, NOT untracked doc!
            (repo / "src" / "auth" / "tests" / "test_login.py").write_text("assert 1 == 1\n", encoding="utf-8")
            (repo / "AGENTS.md").write_text("# Agents\nUpdated.\n", encoding="utf-8")
            _git(repo, "add", ".")
            res_ok = _run_script("check_doc_sync.py", ["--strict", "--json"], cwd=repo)
            self.assertEqual(res_ok.returncode, 0, res_ok.stdout)
            ok_data = json.loads(res_ok.stdout)
            self.assertEqual(ok_data["stale_concepts"], [])
            self.assertEqual(ok_data["untracked_docs"], [])

            # 3. Modifying src/auth/login.py -> MUST detect docs/auth.md as stale & exit 1 under --strict
            (repo / "src" / "auth" / "login.py").write_text("def login(user): return bool(user)\n", encoding="utf-8")
            _git(repo, "add", "src/auth/login.py")
            res_stale = _run_script("check_doc_sync.py", ["--strict", "--json"], cwd=repo)
            self.assertEqual(res_stale.returncode, 1)
            stale_data = json.loads(res_stale.stdout)
            self.assertEqual(len(stale_data["stale_concepts"]), 1)
            self.assertEqual(stale_data["stale_concepts"][0]["path"], "docs/auth.md")
            self.assertEqual(stale_data["stale_concepts"][0]["matched_files"], ["src/auth/login.py"])

            # 4. Updating and staging docs/auth.md -> marks synced_in_diff & exits 0!
            (repo / "docs" / "auth.md").write_text(
                (repo / "docs" / "auth.md").read_text(encoding="utf-8") + "\nUpdated login signature.\n",
                encoding="utf-8",
            )
            _git(repo, "add", "docs/auth.md")
            res_synced = _run_script("check_doc_sync.py", ["--strict", "--json"], cwd=repo)
            self.assertEqual(res_synced.returncode, 0, res_synced.stdout)
            synced_data = json.loads(res_synced.stdout)
            self.assertEqual(synced_data["stale_concepts"], [])
            self.assertEqual(len(synced_data["synced_in_diff"]), 1)

    def test_e2e_okf_sources_expired_stale_after_and_broken_links(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            _init_git_repo(repo)
            (repo / "src").mkdir()
            (repo / "src" / "metrics.py").write_text("MAU = 100\n", encoding="utf-8")
            (repo / "docs").mkdir()
            (repo / "docs" / "index.md").write_text(
                "---\nokf_version: \"0.3\"\ntitle: Docs\n---\n\n# Docs\n\n- [MAU](mau.md)\n",
                encoding="utf-8",
            )
            (repo / "docs" / "mau.md").write_text(
                "---\n"
                "type: Metric\n"
                "title: MAU\n"
                "status: stable\n"
                "stale_after: 2020-01-01T00:00:00Z\n"
                "sources:\n"
                "  - id: metrics-code\n"
                "    resource: src/metrics.py\n"
                "---\n\n"
                "# MAU\n\nSee [Missing](nonexistent.md).\n",
                encoding="utf-8",
            )
            _git(repo, "add", ".")
            _git(repo, "commit", "-m", "init")

            # Change src/metrics.py (tracked via OKF `sources`, not x-doc-sync-patterns!)
            (repo / "src" / "metrics.py").write_text("MAU = 200\n", encoding="utf-8")
            _git(repo, "add", "src/metrics.py")

            res = _run_script("check_doc_sync.py", ["--strict", "--json"], cwd=repo)
            self.assertEqual(res.returncode, 1)
            data = json.loads(res.stdout)
            self.assertEqual([s["path"] for s in data["stale_concepts"]], ["docs/mau.md"])
            self.assertEqual([e["path"] for e in data["expired_concepts"]], ["docs/mau.md"])
            error_msgs = [i["message"] for i in data["conformance_issues"] if i["severity"] == "error"]
            self.assertTrue(any("Broken relative link: nonexistent.md" in m for m in error_msgs))

    def test_e2e_base_ref_pr_diff_check(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            _init_git_repo(repo)
            (repo / "src").mkdir()
            (repo / "src" / "api.py").write_text("v = 1\n", encoding="utf-8")
            (repo / "docs").mkdir()
            (repo / "docs" / "api.md").write_text(
                "---\ntype: API\ntitle: API\nx-doc-sync-patterns:\n  - \"src/api.py\"\n---\n\n# API\n",
                encoding="utf-8",
            )
            _git(repo, "add", ".")
            _git(repo, "commit", "-m", "main commit")

            _git(repo, "checkout", "-b", "feat/api-v2")
            (repo / "src" / "api.py").write_text("v = 2\n", encoding="utf-8")
            _git(repo, "add", "src/api.py")
            _git(repo, "commit", "-m", "update api without docs")

            res = _run_script("check_doc_sync.py", ["--base", "main", "--strict", "--json"], cwd=repo)
            self.assertEqual(res.returncode, 1)
            data = json.loads(res.stdout)
            self.assertEqual(data["diff_source"], "base:main")
            self.assertEqual([s["path"] for s in data["stale_concepts"]], ["docs/api.md"])

    def test_e2e_migrate_v1_to_okf_inplace_and_dry_run(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            _init_git_repo(repo)

            (repo / "src" / "billing").mkdir(parents=True)
            (repo / "src" / "billing" / "stripe.py").write_text("def charge(): pass\n", encoding="utf-8")
            (repo / "docs").mkdir()
            # Pre-existing custom frontmatter that MUST be preserved during migration
            (repo / "docs" / "billing.md").write_text(
                "---\nx-team-owner: payments\n---\n\n# Billing\n\nUses `src/billing/stripe.py`.\n",
                encoding="utf-8",
            )
            (repo / "docs" / "overview.md").write_text(
                "# Overview\n\nHigh level architecture.\n",
                encoding="utf-8",
            )

            # Create legacy v1 manifest with Windows backslashes and noisy "*" catch-all
            manifest_dir = repo / ".agents" / "skills" / "doc-auto-sync"
            manifest_dir.mkdir(parents=True)
            manifest_path = manifest_dir / "tracked_docs.json"
            v1_manifest = {
                "version": "1.0.0",
                "tracked_files": [
                    {
                        "path": r"docs\billing.md",
                        "topics": [
                            {
                                "id": "billing-core",
                                "name": "Billing Core",
                                "version": 4,
                                "description": "Stripe integration and charge flow",
                                "match_patterns": [r"src\billing\**", "*"],
                            }
                        ],
                    },
                    {
                        "path": "docs/overview.md",
                        "topics": [
                            {
                                "id": "overview",
                                "name": "Overview",
                                "version": 2,
                                "description": "Documentation section for Overview",
                                "match_patterns": ["*"],
                            }
                        ],
                    },
                ],
            }
            manifest_path.write_text(json.dumps(v1_manifest, indent=2), encoding="utf-8")
            _git(repo, "add", ".")
            _git(repo, "commit", "-m", "v1 repo")

            # 1. Dry-run must NOT mutate files
            res_dry = _run_script("migrate_v1_to_okf.py", ["--dry-run", "--json"], cwd=repo)
            self.assertEqual(res_dry.returncode, 0, res_dry.stderr)
            dry_data = json.loads(res_dry.stdout)
            self.assertTrue(dry_data["dry_run"])
            self.assertTrue(manifest_path.exists())
            self.assertFalse((repo / "docs" / "index.md").exists())

            # 2. Real migration
            res_mig = _run_script("migrate_v1_to_okf.py", ["--stale-days", "90", "--json"], cwd=repo)
            self.assertEqual(res_mig.returncode, 0, res_mig.stderr)
            mig_data = json.loads(res_mig.stdout)
            self.assertEqual(mig_data["post_check_errors"], [])
            self.assertEqual(len(mig_data["migrated_docs"]), 2)
            # overview.md only had "*" so it should be flagged in needs_patterns
            self.assertEqual(mig_data["needs_patterns"], ["docs/overview.md"])
            # Legacy manifest archived to .v1.bak.json
            self.assertFalse(manifest_path.exists())
            self.assertTrue((manifest_dir / "tracked_docs.v1.bak.json").exists())

            # Verify preserved custom key, normalized POSIX pattern, and stripped "*"
            billing_doc = core.load_okf_document(repo / "docs" / "billing.md", repo)
            self.assertIsNotNone(billing_doc.frontmatter)
            assert billing_doc.frontmatter is not None
            self.assertEqual(billing_doc.frontmatter["x-team-owner"], "payments")
            self.assertEqual(billing_doc.frontmatter["x-doc-sync-patterns"], ["src/billing/**"])
            self.assertEqual(billing_doc.frontmatter["description"], "Stripe integration and charge flow")
            self.assertEqual(billing_doc.frontmatter["x-doc-sync-migrated-from"]["max_topic_version"], 4)

            # Verify migrated OKF bundle works immediately with check_doc_sync.py!
            _git(repo, "add", ".")
            _git(repo, "commit", "-m", "migrated to OKF v0.3")

            (repo / "src" / "billing" / "stripe.py").write_text("def charge(amt): return amt\n", encoding="utf-8")
            _git(repo, "add", "src/billing/stripe.py")
            res_check = _run_script("check_doc_sync.py", ["--strict", "--json"], cwd=repo)
            self.assertEqual(res_check.returncode, 1)
            check_data = json.loads(res_check.stdout)
            self.assertIsNone(check_data["legacy_manifest_path"])
            self.assertEqual([s["path"] for s in check_data["stale_concepts"]], ["docs/billing.md"])

    def test_e2e_migrate_v1_split_topics(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            _init_git_repo(repo)
            (repo / "GUIDE.md").write_text(
                "# Project Guide\n\n"
                "## Authentication\n\nOAuth2 setup details.\n\n"
                "## Deployment\n\nKubernetes deployment guide.\n",
                encoding="utf-8",
            )
            manifest_dir = repo / ".agents" / "skills" / "doc-auto-sync"
            manifest_dir.mkdir(parents=True)
            (manifest_dir / "tracked_docs.json").write_text(
                json.dumps(
                    {
                        "version": "1.0.0",
                        "tracked_files": [
                            {
                                "path": "GUIDE.md",
                                "topics": [
                                    {
                                        "id": "authentication",
                                        "name": "Project Guide - Authentication",
                                        "version": 3,
                                        "description": "OAuth2 auth flow",
                                        "match_patterns": ["src/auth/**"],
                                    },
                                    {
                                        "id": "deployment",
                                        "name": "Project Guide - Deployment",
                                        "version": 1,
                                        "description": "K8s deployment",
                                        "match_patterns": ["deploy/**"],
                                    },
                                ],
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )

            res = _run_script(
                "migrate_v1_to_okf.py",
                ["--split-topics", "--bundle-dir", "knowledge", "--json"],
                cwd=repo,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            data = json.loads(res.stdout)
            self.assertEqual(data["post_check_errors"], [])
            paths = sorted(d["path"] for d in data["migrated_docs"])
            self.assertEqual(paths, ["knowledge/authentication.md", "knowledge/deployment.md"])

            auth_doc = core.load_okf_document(repo / "knowledge" / "authentication.md", repo)
            self.assertTrue(auth_doc.body.startswith("# Authentication"))
            self.assertEqual(auth_doc.frontmatter["x-doc-sync-patterns"], ["src/auth/**"])  # type: ignore[index]

    def test_e2e_install_and_uninstall_git_hook_and_github_action(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            _init_git_repo(repo)
            hook_path = repo / ".git" / "hooks" / "pre-commit"
            hook_path.write_text("#!/bin/sh\necho 'existing user hook'\n", encoding="utf-8")

            # Install both git hook and GitHub Action
            res = _run_script("install_hook.py", ["--git-hook", "--github-action"], cwd=repo)
            self.assertEqual(res.returncode, 0, res.stderr)

            hook_text = hook_path.read_text(encoding="utf-8")
            self.assertIn("existing user hook", hook_text)
            self.assertIn(install_hook.HOOK_START, hook_text)
            self.assertIn(install_hook.HOOK_END, hook_text)

            # Re-install must be idempotent (single block)
            res_again = _run_script("install_hook.py", ["--git-hook"], cwd=repo)
            self.assertEqual(res_again.returncode, 0, res_again.stderr)
            hook_text_again = hook_path.read_text(encoding="utf-8")
            self.assertEqual(hook_text_again.count(install_hook.HOOK_START), 1)

            # Uninstall preserves existing user hook
            res_rm = _run_script("install_hook.py", ["--uninstall-git-hook"], cwd=repo)
            self.assertEqual(res_rm.returncode, 0, res_rm.stderr)
            remaining = hook_path.read_text(encoding="utf-8")
            self.assertIn("existing user hook", remaining)
            self.assertNotIn(install_hook.HOOK_START, remaining)

            # GitHub Actions workflow exists and references --strict
            wf_path = repo / ".github" / "workflows" / "doc-sync.yml"
            self.assertTrue(wf_path.exists())
            wf_text = wf_path.read_text(encoding="utf-8")
            self.assertIn("--base", wf_text)
            self.assertIn("--all --strict", wf_text)

    def test_e2e_migration_idempotency_and_legacy_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            _init_git_repo(repo)
            (repo / "src").mkdir()
            (repo / "src" / "app.py").write_text("x = 1\n", encoding="utf-8")
            (repo / "docs").mkdir()
            (repo / "docs" / "app.md").write_text("# App\n\nCore app docs.\n", encoding="utf-8")

            manifest_dir = repo / ".agents" / "skills" / "doc-auto-sync"
            manifest_dir.mkdir(parents=True)
            (manifest_dir / "tracked_docs.json").write_text(
                json.dumps(
                    {
                        "version": "1.0.0",
                        "tracked_files": [
                            {
                                "path": r"docs\app.md",
                                "topics": [
                                    {
                                        "id": "app-core",
                                        "name": "App Core",
                                        "version": 2,
                                        "description": "Core application behavior",
                                        "match_patterns": ["src/app.py"],
                                    }
                                ],
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            _git(repo, "add", ".")
            _git(repo, "commit", "-m", "v1 initial")

            # Legacy fallback works before migration and reports legacy_manifest_path
            (repo / "src" / "app.py").write_text("x = 2\n", encoding="utf-8")
            _git(repo, "add", "src/app.py")
            res_legacy = _run_script("check_doc_sync.py", ["--strict", "--json"], cwd=repo)
            self.assertEqual(res_legacy.returncode, 1)
            legacy_data = json.loads(res_legacy.stdout)
            self.assertEqual(
                legacy_data["legacy_manifest_path"],
                ".agents/skills/doc-auto-sync/tracked_docs.json",
            )
            self.assertEqual(len(legacy_data["legacy_stale_topics"]), 1)

            # Run migration twice with --keep-manifest -> must remain idempotent
            res_m1 = _run_script("migrate_v1_to_okf.py", ["--keep-manifest", "--json"], cwd=repo)
            self.assertEqual(res_m1.returncode, 0, res_m1.stderr)
            res_m2 = _run_script("migrate_v1_to_okf.py", ["--keep-manifest", "--json"], cwd=repo)
            self.assertEqual(res_m2.returncode, 0, res_m2.stderr)

            doc = core.load_okf_document(repo / "docs" / "app.md", repo)
            self.assertEqual(doc.parse_errors, [])
            assert doc.frontmatter is not None
            self.assertEqual(doc.frontmatter["x-doc-sync-patterns"], ["src/app.py"])
            self.assertEqual(doc.body.count("# App"), 1)

    def test_e2e_index_coverage_warning_and_sync_index_fix(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            _init_git_repo(repo)
            (repo / "docs").mkdir()
            (repo / "docs" / "a.md").write_text("# Alpha\n", encoding="utf-8")

            res_init = _run_script(
                "init_doc_tracking.py", ["--non-interactive", "--dir", "docs"], cwd=repo
            )
            self.assertEqual(res_init.returncode, 0, res_init.stderr)

            # Add a second OKF concept without registering it in docs/index.md
            (repo / "docs" / "b.md").write_text(
                "---\ntype: Guide\ntitle: Beta\n---\n\n# Beta\n", encoding="utf-8"
            )
            res_check = _run_script("check_doc_sync.py", ["--all", "--json"], cwd=repo)
            self.assertEqual(res_check.returncode, 0)
            data = json.loads(res_check.stdout)
            warn_msgs = [i["message"] for i in data["conformance_issues"] if i["severity"] == "warning"]
            self.assertTrue(any("docs/b.md" in m and "docs/index.md" in m for m in warn_msgs))

            # Run --sync-index and confirm warning disappears
            res_sync = _run_script("init_doc_tracking.py", ["--sync-index", "--dir", "docs"], cwd=repo)
            self.assertEqual(res_sync.returncode, 0, res_sync.stderr)
            res_after = _run_script("check_doc_sync.py", ["--all", "--json"], cwd=repo)
            after_data = json.loads(res_after.stdout)
            self.assertEqual(after_data["conformance_issues"], [])


if __name__ == "__main__":
    unittest.main()
