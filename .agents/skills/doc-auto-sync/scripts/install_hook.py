#!/usr/bin/env python3
"""
install_hook.py: Cross-platform installer for Git pre-commit hook and GitHub Action CI workflow.

Enforces deterministic documentation sync and OKF v0.3 conformance without relying solely
on LLM prompt compliance.
"""

from __future__ import annotations

import argparse
import os
import stat
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from doc_sync_core import (  # noqa: E402
    Colors,
    configure_terminal,
    normalize_posix,
    resolve_repo_root,
)

HOOK_START = "# >>> doc-auto-sync >>>"
HOOK_END = "# <<< doc-auto-sync <<<"


def _build_hook_block(check_script_rel: str) -> str:
    return (
        f"{HOOK_START}\n"
        f'DOC_SYNC_SCRIPT="{check_script_rel}"\n'
        'if [ -f "$DOC_SYNC_SCRIPT" ]; then\n'
        "  if command -v python3 >/dev/null 2>&1; then\n"
        '    python3 "$DOC_SYNC_SCRIPT" --strict || exit 1\n'
        "  elif command -v python >/dev/null 2>&1; then\n"
        '    python "$DOC_SYNC_SCRIPT" --strict || exit 1\n'
        "  else\n"
        '    echo "[doc-auto-sync] Python not found; skipping pre-commit check."\n'
        "  fi\n"
        "fi\n"
        f"{HOOK_END}\n"
    )


def _resolve_check_script_rel(repo_root: Path) -> str:
    candidates = [
        repo_root / ".agents" / "skills" / "doc-auto-sync" / "scripts" / "check_doc_sync.py",
        repo_root / ".claude" / "skills" / "doc-auto-sync" / "scripts" / "check_doc_sync.py",
        repo_root / "scripts" / "check_doc_sync.py",
    ]
    for candidate in candidates:
        if candidate.exists():
            return normalize_posix(candidate.relative_to(repo_root))
    return ".agents/skills/doc-auto-sync/scripts/check_doc_sync.py"


def install_git_pre_commit_hook(repo_root: Path) -> Path:
    """Install or update a guarded doc-auto-sync block in .git/hooks/pre-commit."""
    git_dir = repo_root / ".git"
    if not git_dir.exists():
        raise FileNotFoundError(f"Not a git repository: {repo_root}")

    hooks_dir = git_dir / "hooks"
    hooks_dir.mkdir(parents=True, exist_ok=True)
    hook_path = hooks_dir / "pre-commit"

    check_rel = _resolve_check_script_rel(repo_root)
    block = _build_hook_block(check_rel)

    if hook_path.exists():
        existing = hook_path.read_text(encoding="utf-8").replace("\r\n", "\n")
        if HOOK_START in existing and HOOK_END in existing:
            before = existing.split(HOOK_START, 1)[0]
            after = existing.split(HOOK_END, 1)[1].lstrip("\n")
            updated = before + block + (after if after else "")
        else:
            sep = "\n" if existing and not existing.endswith("\n") else ""
            updated = existing + sep + "\n" + block
    else:
        updated = "#!/bin/sh\nset -e\n\n" + block

    hook_path.write_text(updated, encoding="utf-8", newline="\n")
    if os.name != "nt":
        current_mode = hook_path.stat().st_mode
        hook_path.chmod(current_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return hook_path


def uninstall_git_pre_commit_hook(repo_root: Path) -> bool:
    """Remove only the guarded doc-auto-sync block from .git/hooks/pre-commit."""
    hook_path = repo_root / ".git" / "hooks" / "pre-commit"
    if not hook_path.exists():
        return False

    existing = hook_path.read_text(encoding="utf-8").replace("\r\n", "\n")
    if HOOK_START not in existing or HOOK_END not in existing:
        return False

    before = existing.split(HOOK_START, 1)[0].rstrip("\n")
    after = existing.split(HOOK_END, 1)[1].lstrip("\n")
    remaining = "\n".join(part for part in (before, after) if part.strip())

    # If only the default shebang remains, delete the hook file cleanly
    stripped_lines = [
        line.strip()
        for line in remaining.splitlines()
        if line.strip() and not line.strip().startswith("#!") and line.strip() != "set -e"
    ]
    if not stripped_lines:
        hook_path.unlink()
    else:
        hook_path.write_text(remaining + "\n", encoding="utf-8", newline="\n")
    return True


def install_github_action(repo_root: Path) -> Path:
    """Create a GitHub Actions workflow enforcing PR doc-sync and weekly OKF audits."""
    check_rel = _resolve_check_script_rel(repo_root)
    workflow_dir = repo_root / ".github" / "workflows"
    workflow_dir.mkdir(parents=True, exist_ok=True)
    workflow_path = workflow_dir / "doc-sync.yml"

    workflow_content = (
        "name: Documentation Sync & OKF Conformance\n\n"
        "on:\n"
        "  pull_request:\n"
        "  schedule:\n"
        '    - cron: "0 9 * * 1"\n'
        "  workflow_dispatch:\n\n"
        "jobs:\n"
        "  doc-sync:\n"
        "    runs-on: ubuntu-latest\n"
        "    steps:\n"
        "      - uses: actions/checkout@v4\n"
        "        with:\n"
        "          fetch-depth: 0\n\n"
        "      - uses: actions/setup-python@v5\n"
        "        with:\n"
        '          python-version: "3.12"\n\n'
        "      - name: Check PR documentation sync and OKF conformance\n"
        "        if: github.event_name == 'pull_request'\n"
        f'        run: python3 "{check_rel}" --base "origin/${{{{ github.base_ref }}}}" --strict\n\n'
        "      - name: Audit OKF freshness (stale_after) and conformance\n"
        "        if: github.event_name != 'pull_request'\n"
        f'        run: python3 "{check_rel}" --all --strict\n'
    )
    workflow_path.write_text(workflow_content, encoding="utf-8", newline="\n")
    return workflow_path


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Install Git pre-commit hook and/or GitHub Action for doc-auto-sync."
    )
    parser.add_argument(
        "--repo",
        default=None,
        help="Path to repository root (default: auto-detected from git).",
    )
    parser.add_argument(
        "--git-hook",
        action="store_true",
        help="Install guarded doc-auto-sync pre-commit hook into .git/hooks/pre-commit.",
    )
    parser.add_argument(
        "--uninstall-git-hook",
        action="store_true",
        help="Remove doc-auto-sync block from .git/hooks/pre-commit.",
    )
    parser.add_argument(
        "--github-action",
        action="store_true",
        help="Generate .github/workflows/doc-sync.yml for PR and scheduled OKF audits.",
    )
    parser.add_argument(
        "--no-color",
        action="store_true",
        help="Disable ANSI terminal colors.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    configure_terminal(no_color=args.no_color)

    if not (args.git_hook or args.uninstall_git_hook or args.github_action):
        # Default to installing the git pre-commit hook when invoked with no flags
        args.git_hook = True

    repo_root = resolve_repo_root(args.repo)

    try:
        if args.git_hook:
            hook_path = install_git_pre_commit_hook(repo_root)
            print(f"{Colors.green()}✔ Installed git pre-commit hook at {hook_path}{Colors.reset()}")

        if args.uninstall_git_hook:
            removed = uninstall_git_pre_commit_hook(repo_root)
            if removed:
                print(f"{Colors.green()}✔ Removed doc-auto-sync block from git pre-commit hook.{Colors.reset()}")
            else:
                print(f"{Colors.yellow()}ℹ No doc-auto-sync pre-commit hook block found.{Colors.reset()}")

        if args.github_action:
            wf_path = install_github_action(repo_root)
            print(f"{Colors.green()}✔ Generated GitHub Actions workflow at {wf_path}{Colors.reset()}")
    except Exception as exc:
        print(f"{Colors.red()}✖ Error: {exc}{Colors.reset()}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
