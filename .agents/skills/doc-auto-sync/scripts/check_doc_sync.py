#!/usr/bin/env python3
"""
check_doc_sync.py: Deterministic pre-commit and CI documentation sync checker (OKF v0.3 native).

Evaluates:
1. Code-driven staleness via OKF frontmatter (`x-doc-sync-patterns` and local `sources`)
2. Time-driven staleness via OKF `stale_after` RFC 3339 timestamps
3. OKF v0.3 structural conformance (frontmatter, timestamps, relative links, `index.md` coverage)
4. Untracked documentation files in the current diff (ignoring operational/meta files)
5. Optional legacy v1 `tracked_docs.json` fallback with migration prompt
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

# Ensure sibling core module is importable regardless of working directory
SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from doc_sync_core import (  # noqa: E402
    Colors,
    OKFDocument,
    configure_terminal,
    derive_trust_tier,
    discover_markdown_files,
    extract_relative_md_links,
    find_legacy_manifest,
    get_git_changed_files,
    load_okf_document,
    match_patterns,
    normalize_posix,
    parse_rfc3339,
    resolve_repo_root,
    should_ignore_path,
    utc_now,
    validate_okf_document,
)


@dataclass
class StaleConcept:
    path: str
    title: str
    type: str
    trust_tier: str
    matched_files: list[str]
    matched_patterns: list[str]
    status: str | None = None


@dataclass
class SyncedConcept:
    path: str
    title: str
    matched_files: list[str]


@dataclass
class ExpiredConcept:
    path: str
    title: str
    stale_after: str
    trust_tier: str


@dataclass
class ConformanceIssue:
    path: str
    severity: str  # "error" or "warning"
    message: str


@dataclass
class LegacyStaleTopic:
    doc_path: str
    topic_id: str
    topic_name: str
    version: int | str | None
    description: str | None
    matched_files: list[str]


@dataclass
class SyncReport:
    repo_root: str
    diff_source: str
    changed_files: list[str] = field(default_factory=list)
    okf_concepts_scanned: int = 0
    stale_concepts: list[StaleConcept] = field(default_factory=list)
    synced_in_diff: list[SyncedConcept] = field(default_factory=list)
    expired_concepts: list[ExpiredConcept] = field(default_factory=list)
    conformance_issues: list[ConformanceIssue] = field(default_factory=list)
    untracked_docs: list[str] = field(default_factory=list)
    legacy_manifest_path: str | None = None
    legacy_stale_topics: list[LegacyStaleTopic] = field(default_factory=list)

    @property
    def error_count(self) -> int:
        return sum(1 for issue in self.conformance_issues if issue.severity == "error")

    @property
    def warning_count(self) -> int:
        return sum(1 for issue in self.conformance_issues if issue.severity == "warning")

    @property
    def has_failures(self) -> bool:
        return bool(
            self.stale_concepts
            or self.expired_concepts
            or self.legacy_stale_topics
            or self.error_count > 0
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "repo_root": self.repo_root,
            "diff_source": self.diff_source,
            "changed_files_count": len(self.changed_files),
            "okf_concepts_scanned": self.okf_concepts_scanned,
            "has_failures": self.has_failures,
            "stale_concepts": [asdict(item) for item in self.stale_concepts],
            "synced_in_diff": [asdict(item) for item in self.synced_in_diff],
            "expired_concepts": [asdict(item) for item in self.expired_concepts],
            "conformance_issues": [asdict(item) for item in self.conformance_issues],
            "untracked_docs": self.untracked_docs,
            "legacy_manifest_path": self.legacy_manifest_path,
            "legacy_stale_topics": [asdict(item) for item in self.legacy_stale_topics],
        }


def _find_okf_bundle_dirs(docs: list[OKFDocument]) -> dict[Path, OKFDocument]:
    """Identify directories containing an OKF index.md file."""
    bundles: dict[Path, OKFDocument] = {}
    for doc in docs:
        if doc.filename == "index.md" and doc.frontmatter is not None:
            if "okf_version" in doc.frontmatter or "title" in doc.frontmatter:
                bundles[doc.abs_path.parent] = doc
    return bundles


def _is_inside_bundle(doc: OKFDocument, bundle_dirs: dict[Path, OKFDocument]) -> Path | None:
    """Return the nearest ancestor OKF bundle directory for a document, if any."""
    current = doc.abs_path.parent
    while True:
        if current in bundle_dirs:
            return current
        parent = current.parent
        if parent == current:
            return None
        current = parent


def _check_index_coverage(
    docs: list[OKFDocument], bundle_dirs: dict[Path, OKFDocument]
) -> list[ConformanceIssue]:
    """Verify that OKF concepts inside a bundle directory are linked from its index.md."""
    issues: list[ConformanceIssue] = []

    for bundle_dir, index_doc in bundle_dirs.items():
        linked_paths: set[Path] = set()
        for rel_target in extract_relative_md_links(index_doc.body):
            resolved = (bundle_dir / rel_target).resolve()
            linked_paths.add(resolved)

        for doc in docs:
            if doc.is_reserved or not doc.is_okf_concept:
                continue
            nearest = _is_inside_bundle(doc, bundle_dirs)
            if nearest != bundle_dir:
                continue
            if doc.abs_path.resolve() not in linked_paths:
                issues.append(
                    ConformanceIssue(
                        path=index_doc.rel_path,
                        severity="warning",
                        message=f"OKF concept '{doc.rel_path}' is not linked from '{index_doc.rel_path}'.",
                    )
                )

    return issues


def _evaluate_legacy_manifest(
    manifest_path: Path,
    changed_files: list[str],
    changed_set: set[str],
    report: SyncReport,
) -> set[str]:
    """Evaluate a legacy v1 tracked_docs.json manifest with fixed POSIX glob matching."""
    tracked_paths: set[str] = set()
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        report.conformance_issues.append(
            ConformanceIssue(
                path=normalize_posix(manifest_path),
                severity="error",
                message=f"Failed to read legacy tracked_docs.json: {exc}",
            )
        )
        return tracked_paths

    for file_entry in manifest.get("tracked_files", []):
        raw_doc_path = file_entry.get("path")
        if not isinstance(raw_doc_path, str) or not raw_doc_path.strip():
            continue
        doc_path = normalize_posix(raw_doc_path)
        tracked_paths.add(doc_path)

        for topic in file_entry.get("topics", []):
            patterns = topic.get("match_patterns", [])
            if not isinstance(patterns, list):
                continue

            matched_files: list[str] = []
            for changed in changed_files:
                if changed == doc_path:
                    continue
                if match_patterns(changed, patterns):
                    matched_files.append(changed)

            if matched_files:
                if doc_path in changed_set:
                    # Doc was already updated in the same staged/PR diff
                    continue
                report.legacy_stale_topics.append(
                    LegacyStaleTopic(
                        doc_path=doc_path,
                        topic_id=str(topic.get("id", "unknown")),
                        topic_name=str(topic.get("name", "Unnamed Topic")),
                        version=topic.get("version"),
                        description=topic.get("description"),
                        matched_files=matched_files,
                    )
                )

    return tracked_paths


def run_sync_check(
    repo_root: Path,
    docs_dirs: list[str] | None = None,
    base_ref: str | None = None,
    audit_all: bool = False,
    allow_legacy: bool = True,
) -> SyncReport:
    """Execute full documentation sync and OKF v0.3 conformance evaluation."""
    if audit_all:
        changed_files: list[str] = []
        diff_source = "full-audit"
    else:
        changed_files, diff_source = get_git_changed_files(repo_root, base_ref=base_ref)

    changed_set = set(changed_files)
    report = SyncReport(
        repo_root=normalize_posix(repo_root),
        diff_source=diff_source,
        changed_files=changed_files,
    )

    # Discover and parse Markdown documents
    md_paths = discover_markdown_files(repo_root, docs_dirs=docs_dirs)
    docs = [load_okf_document(p, repo_root) for p in md_paths]
    bundle_dirs = _find_okf_bundle_dirs(docs)

    tracked_doc_paths: set[str] = set()
    now_utc = utc_now()

    for doc in docs:
        in_bundle = _is_inside_bundle(doc, bundle_dirs) is not None
        is_managed = doc.is_okf_concept or doc.is_reserved or in_bundle

        if doc.is_okf_concept:
            report.okf_concepts_scanned += 1
            tracked_doc_paths.add(doc.rel_path)
        elif doc.is_reserved and in_bundle:
            tracked_doc_paths.add(doc.rel_path)

        # Conformance checks apply to any doc with OKF frontmatter or inside an OKF bundle
        if is_managed or doc.frontmatter is not None or doc.parse_errors:
            errors, warnings = validate_okf_document(
                doc, repo_root=repo_root, require_okf=in_bundle
            )
            for err in errors:
                report.conformance_issues.append(
                    ConformanceIssue(path=doc.rel_path, severity="error", message=err)
                )
            for warn in warnings:
                report.conformance_issues.append(
                    ConformanceIssue(path=doc.rel_path, severity="warning", message=warn)
                )

        if not doc.is_okf_concept:
            continue

        trust_tier = derive_trust_tier(doc.frontmatter)

        # 1. Time-driven staleness check (`stale_after`)
        if doc.frontmatter and doc.status != "deprecated":
            stale_raw = doc.frontmatter.get("stale_after")
            stale_dt = parse_rfc3339(stale_raw)
            if stale_dt is not None and stale_dt < now_utc:
                report.expired_concepts.append(
                    ExpiredConcept(
                        path=doc.rel_path,
                        title=doc.title,
                        stale_after=str(stale_raw),
                        trust_tier=trust_tier,
                    )
                )

        # 2. Code-driven staleness check (`x-doc-sync-patterns` + local `sources`)
        if changed_files:
            patterns = doc.get_sync_patterns()
            if patterns:
                matched_files: list[str] = []
                matched_pats: list[str] = []
                for changed in changed_files:
                    if changed == doc.rel_path:
                        continue
                    hits = match_patterns(changed, patterns)
                    if hits:
                        matched_files.append(changed)
                        for h in hits:
                            if h not in matched_pats:
                                matched_pats.append(h)

                if matched_files:
                    if doc.rel_path in changed_set:
                        report.synced_in_diff.append(
                            SyncedConcept(
                                path=doc.rel_path,
                                title=doc.title,
                                matched_files=matched_files,
                            )
                        )
                    else:
                        report.stale_concepts.append(
                            StaleConcept(
                                path=doc.rel_path,
                                title=doc.title,
                                type=doc.concept_type or "Concept",
                                trust_tier=trust_tier,
                                matched_files=matched_files,
                                matched_patterns=matched_pats,
                                status=doc.status,
                            )
                        )

    # 3. Bundle index.md coverage check
    report.conformance_issues.extend(_check_index_coverage(docs, bundle_dirs))

    # 4. Legacy v1 manifest fallback
    legacy_manifest = find_legacy_manifest(repo_root) if allow_legacy else None
    if legacy_manifest is not None:
        report.legacy_manifest_path = normalize_posix(
            legacy_manifest.resolve().relative_to(repo_root.resolve())
        )
        legacy_tracked = _evaluate_legacy_manifest(
            legacy_manifest, changed_files, changed_set, report
        )
        tracked_doc_paths |= legacy_tracked

    # 5. Untracked Markdown file alerts (respecting operational/meta ignore list)
    for changed in changed_files:
        if not changed.lower().endswith(".md"):
            continue
        if should_ignore_path(changed):
            continue
        if changed not in tracked_doc_paths:
            # Skip deleted markdown files
            if (repo_root / changed).exists():
                report.untracked_docs.append(changed)

    return report


def print_human_report(report: SyncReport) -> None:
    """Print a concise, token-efficient terminal report."""
    b = Colors.bold()
    r = Colors.reset()
    c = Colors.cyan()
    g = Colors.green()
    y = Colors.yellow()
    red = Colors.red()
    m = Colors.magenta()
    d = Colors.dim()

    if report.diff_source == "full-audit":
        print(
            f"\n{b}{c}Auditing {report.okf_concepts_scanned} OKF concept(s) for freshness and conformance...{r}\n"
        )
    elif not report.changed_files:
        print(
            f"{g}✔ No changed files detected ({report.diff_source}). Scanned {report.okf_concepts_scanned} OKF concept(s).{r}"
        )
    else:
        print(
            f"\n{b}{c}Checking doc sync ({report.diff_source}): {len(report.changed_files)} changed file(s), "
            f"{report.okf_concepts_scanned} OKF concept(s)...{r}\n"
        )

    if report.synced_in_diff:
        print(f"{g}✔ Already updated in current diff ({len(report.synced_in_diff)}):{r}")
        for item in report.synced_in_diff:
            print(f"  • [{item.path}] {item.title} {d}(matched: {', '.join(item.matched_files[:3])}){r}")
        print()

    if report.stale_concepts:
        print(f"{b}{y}⚠ Stale OKF Concepts Detected ({len(report.stale_concepts)}):{r}")
        for item in report.stale_concepts:
            print(
                f"  • {b}[{item.path}]{r} {c}{item.title}{r} "
                f"{d}(type: {item.type} | trust: {item.trust_tier}){r}"
            )
            print(f"    {d}Triggered by: {', '.join(item.matched_files)}{r}")
        print(
            f"\n{m}Action Required:{r} Update only the affected OKF concept(s), refresh "
            "`generated.by`/`generated.at` (RFC 3339 UTC), append an entry to `log.md`, and stage them.\n"
        )

    if report.expired_concepts:
        print(f"{b}{y}⚠ Expired OKF Concepts (`stale_after` passed) ({len(report.expired_concepts)}):{r}")
        for item in report.expired_concepts:
            print(
                f"  • {b}[{item.path}]{r} {c}{item.title}{r} "
                f"{d}(stale_after: {item.stale_after} | trust: {item.trust_tier}){r}"
            )
        print(
            f"\n{m}Action Required:{r} Re-verify content against the codebase and renew `stale_after` + `generated`/`verified`.\n"
        )

    if report.legacy_stale_topics:
        print(f"{b}{y}⚠ Stale Legacy v1 Topics ({len(report.legacy_stale_topics)}):{r}")
        for item in report.legacy_stale_topics:
            print(
                f"  • {b}[{item.doc_path}]{r} {c}{item.topic_name}{r} "
                f"{d}(id: {item.topic_id} | v{item.version}){r}"
            )
            print(f"    {d}Triggered by: {', '.join(item.matched_files)}{r}")
        print()

    errors = [i for i in report.conformance_issues if i.severity == "error"]
    warnings = [i for i in report.conformance_issues if i.severity == "warning"]

    if errors:
        print(f"{b}{red}✖ OKF Conformance Errors ({len(errors)}):{r}")
        for err in errors:
            print(f"  • [{err.path}] {err.message}")
        print()

    if warnings:
        print(f"{b}{y}⚠ OKF Conformance Warnings ({len(warnings)}):{r}")
        for warn in warnings:
            print(f"  • [{warn.path}] {warn.message}")
        print()

    if report.untracked_docs:
        print(f"{b}{y}⚠ Untracked Documentation Files in Diff ({len(report.untracked_docs)}):{r}")
        for umd in report.untracked_docs:
            print(f"  • {y}{umd}{r}")
        print(
            f"  {d}Hint: Add OKF frontmatter (at least `type:` and `x-doc-sync-patterns:`) or run init_doc_tracking.py.{r}\n"
        )

    if report.legacy_manifest_path:
        print(
            f"{y}ℹ Legacy v1 manifest detected at '{report.legacy_manifest_path}'.{r}\n"
            f"  {d}Upgrade to OKF v0.3 with: python3 .agents/skills/doc-auto-sync/scripts/migrate_v1_to_okf.py --dry-run{r}\n"
        )

    if not report.has_failures and not report.untracked_docs:
        print(f"{g}✔ Documentation is synchronized and OKF v0.3 compliant. (Tokens saved!){r}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Check documentation staleness and OKF v0.3 conformance against git changes."
    )
    parser.add_argument(
        "--repo",
        default=None,
        help="Path to the repository root (default: auto-detected from git).",
    )
    parser.add_argument(
        "--docs-dir",
        action="append",
        default=None,
        help="Restrict OKF scanning to specific directory/directories (repeatable).",
    )
    parser.add_argument(
        "--base",
        default=None,
        help="Compare HEAD against a base git ref (e.g. origin/main) for CI/PR checks.",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        dest="audit_all",
        help="Audit all OKF concepts for stale_after and conformance without requiring a git diff.",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Exit with code 1 when stale docs, expired stale_after, or OKF errors are detected.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Output compact machine-readable JSON (ideal for AI agents and CI).",
    )
    parser.add_argument(
        "--no-legacy",
        action="store_true",
        help="Ignore legacy v1 tracked_docs.json manifests.",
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
    report = run_sync_check(
        repo_root=repo_root,
        docs_dirs=args.docs_dir,
        base_ref=args.base,
        audit_all=args.audit_all,
        allow_legacy=not args.no_legacy,
    )

    if args.as_json:
        print(json.dumps(report.to_dict(), indent=2, ensure_ascii=False))
    else:
        print_human_report(report)

    if args.strict and report.has_failures:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
