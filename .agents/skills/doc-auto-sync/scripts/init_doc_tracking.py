#!/usr/bin/env python3
"""
init_doc_tracking.py: Initialize OKF v0.3 documentation tracking for a repository.

Supports both interactive human setup and deterministic `--non-interactive` execution
for AI coding agents and CI pipelines.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from doc_sync_core import (  # noqa: E402
    Colors,
    DOC_SYNC_VERSION,
    OKFDocument,
    RESERVED_OKF_FILES,
    append_log_entry,
    configure_terminal,
    discover_markdown_files,
    extract_title_from_markdown,
    infer_concept_type,
    infer_local_code_patterns,
    load_okf_document,
    normalize_posix,
    render_index_md,
    resolve_repo_root,
    utc_future_iso,
    utc_now_iso,
    write_markdown_with_frontmatter,
)


@dataclass
class InitResult:
    repo_root: str
    bundle_dir: str
    dry_run: bool
    initialized_files: list[str] = field(default_factory=list)
    updated_files: list[str] = field(default_factory=list)
    skipped_files: list[str] = field(default_factory=list)
    index_path: str | None = None
    log_path: str | None = None
    needs_patterns: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _prompt_selection(md_files: list[Path], repo_root: Path) -> list[Path]:
    print(f"\n{Colors.bold()}{Colors.cyan()}Discovered Markdown files:{Colors.reset()}")
    for idx, md_file in enumerate(md_files):
        rel = normalize_posix(md_file.relative_to(repo_root))
        print(f"  {Colors.magenta()}[{idx}]{Colors.reset()} {rel}")

    print()
    try:
        choice = input(
            "Enter file numbers to initialize as OKF concepts (comma-separated), or 'all' [all]: "
        ).strip()
    except (EOFError, KeyboardInterrupt):
        print()
        return []

    if not choice or choice.lower() == "all":
        return list(md_files)

    selected: list[Path] = []
    for token in choice.split(","):
        token = token.strip()
        if token.isdigit():
            idx = int(token)
            if 0 <= idx < len(md_files) and md_files[idx] not in selected:
                selected.append(md_files[idx])
    return selected


def run_init(
    repo_root: Path,
    bundle_dir_rel: str = "docs",
    non_interactive: bool = False,
    actor: str = f"agent:doc-auto-sync/{DOC_SYNC_VERSION}",
    default_type: str | None = None,
    default_status: str = "draft",
    stale_days: int | None = None,
    sync_index_only: bool = False,
    all_repo: bool = False,
    dry_run: bool = False,
) -> InitResult:
    """Initialize or refresh an OKF v0.3 documentation bundle."""
    bundle_dir = (repo_root / bundle_dir_rel).resolve()
    result = InitResult(
        repo_root=normalize_posix(repo_root),
        bundle_dir=normalize_posix(bundle_dir.relative_to(repo_root)),
        dry_run=dry_run,
    )

    scan_dirs = None if all_repo else ([bundle_dir_rel] if bundle_dir.exists() else None)
    discovered = discover_markdown_files(repo_root, docs_dirs=scan_dirs)
    candidate_files = [p for p in discovered if p.name not in RESERVED_OKF_FILES]

    if sync_index_only:
        selected_files = candidate_files
    elif not candidate_files:
        selected_files = []
    elif non_interactive or not sys.stdin.isatty():
        selected_files = candidate_files
    else:
        selected_files = _prompt_selection(candidate_files, repo_root)

    now_iso = utc_now_iso()
    stale_iso = utc_future_iso(stale_days) if stale_days and stale_days > 0 else None

    concepts: list[OKFDocument] = []

    for abs_path in selected_files:
        doc = load_okf_document(abs_path, repo_root)
        rel = doc.rel_path

        if sync_index_only:
            if doc.is_okf_concept:
                concepts.append(doc)
            continue

        if doc.parse_errors:
            result.skipped_files.append(rel)
            continue

        if doc.frontmatter is None:
            inferred_patterns = infer_local_code_patterns(doc.body, repo_root)
            fm: dict[str, Any] = {
                "type": default_type or infer_concept_type(rel),
                "title": extract_title_from_markdown(doc.body, abs_path.stem),
                "status": default_status,
                "generated": {
                    "by": actor,
                    "at": now_iso,
                },
                "x-doc-sync-patterns": inferred_patterns,
            }
            if stale_iso:
                fm["stale_after"] = stale_iso

            if not dry_run:
                write_markdown_with_frontmatter(abs_path, fm, doc.body)
            result.initialized_files.append(rel)
            if not inferred_patterns:
                result.needs_patterns.append(rel)

            concepts.append(
                OKFDocument(
                    rel_path=rel,
                    abs_path=abs_path,
                    frontmatter=fm,
                    body=doc.body,
                )
            )
        else:
            # Preserve all existing keys (OKF v0.3 requirement) and fill missing essentials
            fm = dict(doc.frontmatter)
            modified = False
            if not isinstance(fm.get("type"), str) or not str(fm.get("type")).strip():
                fm["type"] = default_type or infer_concept_type(rel)
                modified = True
            if "x-doc-sync-patterns" not in fm:
                inferred_patterns = infer_local_code_patterns(doc.body, repo_root)
                fm["x-doc-sync-patterns"] = inferred_patterns
                modified = True
            if "generated" not in fm:
                fm["generated"] = {"by": actor, "at": now_iso}
                modified = True
            if stale_iso and "stale_after" not in fm:
                fm["stale_after"] = stale_iso
                modified = True

            if modified:
                if not dry_run:
                    write_markdown_with_frontmatter(abs_path, fm, doc.body)
                result.updated_files.append(rel)
            else:
                result.skipped_files.append(rel)

            if not doc.get_sync_patterns() and not fm.get("x-doc-sync-patterns"):
                result.needs_patterns.append(rel)

            concepts.append(
                OKFDocument(
                    rel_path=rel,
                    abs_path=abs_path,
                    frontmatter=fm,
                    body=doc.body,
                )
            )

    # Create or update bundle index.md and log.md
    index_path = bundle_dir / "index.md"
    log_path = bundle_dir / "log.md"
    result.index_path = normalize_posix(index_path.relative_to(repo_root))
    result.log_path = normalize_posix(log_path.relative_to(repo_root))

    if not dry_run:
        bundle_dir.mkdir(parents=True, exist_ok=True)
        index_content = render_index_md(bundle_dir, repo_root, concepts)
        index_path.write_text(index_content, encoding="utf-8")

        if result.initialized_files or result.updated_files or not log_path.exists():
            summary = (
                f"**Init**: Initialized OKF v0.3 bundle (`{len(result.initialized_files)}` new, "
                f"`{len(result.updated_files)}` updated, `{len(concepts)}` total concepts)."
            )
            append_log_entry(log_path, summary)

    return result


def print_human_result(result: InitResult) -> None:
    b = Colors.bold()
    r = Colors.reset()
    c = Colors.cyan()
    g = Colors.green()
    y = Colors.yellow()
    d = Colors.dim()

    prefix = "[DRY RUN] " if result.dry_run else ""
    print(f"\n{b}{c}{prefix}OKF v0.3 Documentation Tracking Initialization{r}")
    print(f"  Bundle directory: {result.bundle_dir}")

    if result.initialized_files:
        print(f"\n{g}✔ Initialized OKF frontmatter ({len(result.initialized_files)}):{r}")
        for path in result.initialized_files:
            print(f"  • {path}")

    if result.updated_files:
        print(f"\n{g}✔ Updated existing frontmatter ({len(result.updated_files)}):{r}")
        for path in result.updated_files:
            print(f"  • {path}")

    if result.skipped_files:
        print(f"\n{d}• Already OKF-configured / skipped ({len(result.skipped_files)}):{r}")
        for path in result.skipped_files:
            print(f"  • {path}")

    print(f"\n{g}✔ Bundle index:{r} {result.index_path}")
    print(f"{g}✔ Knowledge log:{r} {result.log_path}")

    if result.needs_patterns:
        print(f"\n{y}⚠ Concepts with empty `x-doc-sync-patterns` ({len(result.needs_patterns)}):{r}")
        for path in result.needs_patterns:
            print(f"  • {path}")
        print(
            f"  {d}Add specific code glob patterns (e.g. `src/auth/**`) or `sources` to enable code-driven sync.{r}"
        )

    print()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Initialize OKF v0.3 documentation frontmatter, index.md, and log.md."
    )
    parser.add_argument(
        "--repo",
        default=None,
        help="Path to the repository root (default: auto-detected from git).",
    )
    parser.add_argument(
        "--dir",
        default="docs",
        dest="bundle_dir",
        help="Target OKF bundle directory relative to repo root (default: docs).",
    )
    parser.add_argument(
        "--non-interactive",
        action="store_true",
        help="Run without interactive prompts (ideal for AI agents and CI).",
    )
    parser.add_argument(
        "--all-repo",
        action="store_true",
        help="Scan Markdown files across the entire repository instead of only --dir.",
    )
    parser.add_argument(
        "--sync-index",
        action="store_true",
        help="Only regenerate index.md from existing OKF concepts without modifying concepts.",
    )
    parser.add_argument(
        "--actor",
        default=f"agent:doc-auto-sync/{DOC_SYNC_VERSION}",
        help="OKF actor string for generated.by (default: agent:doc-auto-sync/2.0.0).",
    )
    parser.add_argument(
        "--type",
        default=None,
        dest="default_type",
        help="Override inferred OKF concept type for newly initialized files.",
    )
    parser.add_argument(
        "--status",
        default="draft",
        choices=["draft", "stable", "deprecated"],
        help="Initial lifecycle status for newly initialized files (default: draft).",
    )
    parser.add_argument(
        "--stale-days",
        type=int,
        default=None,
        help="Optional freshness review window in days to populate `stale_after`.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview changes without writing files.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Emit machine-readable JSON summary.",
    )
    parser.add_argument(
        "--no-color",
        action="store_true",
        help="Disable ANSI terminal colors.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    configure_terminal(no_color=args.no_color or args.as_json)

    repo_root = resolve_repo_root(args.repo)
    result = run_init(
        repo_root=repo_root,
        bundle_dir_rel=args.bundle_dir,
        non_interactive=args.non_interactive,
        actor=args.actor,
        default_type=args.default_type,
        default_status=args.status,
        stale_days=args.stale_days,
        sync_index_only=args.sync_index,
        all_repo=args.all_repo,
        dry_run=args.dry_run,
    )

    if args.as_json:
        print(json.dumps(result.to_dict(), indent=2, ensure_ascii=False))
    else:
        print_human_result(result)
    return 0


if __name__ == "__main__":
    sys.exit(main())
