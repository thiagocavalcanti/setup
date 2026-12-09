#!/usr/bin/env python3
"""
migrate_v1_to_okf.py: Upgrade doc-auto-sync v1 repositories (`tracked_docs.json`) to OKF v0.3.

Key guarantees:
- Non-destructive by default: injects/merges OKF v0.3 YAML frontmatter in-place while
  preserving any existing frontmatter keys and archives `tracked_docs.json` to `.v1.bak.json`
- Normalizes Windows backslashes in paths and glob patterns to POSIX forward slashes
- Strips noisy v1 catch-all `["*"]` patterns by default (with grounded path inference fallback)
- Optional `--split-topics` mode splits multi-topic Markdown documents into atomic OKF concepts
- Idempotent and supports `--dry-run`, `--json`, and automatic post-migration OKF validation
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from check_doc_sync import run_sync_check  # noqa: E402
from doc_sync_core import (  # noqa: E402
    Colors,
    DOC_SYNC_VERSION,
    OKFDocument,
    append_log_entry,
    configure_terminal,
    extract_title_from_markdown,
    find_legacy_manifest,
    infer_concept_type,
    infer_local_code_patterns,
    load_okf_document,
    normalize_posix,
    render_index_md,
    resolve_repo_root,
    slugify,
    utc_future_iso,
    utc_now_iso,
    write_markdown_with_frontmatter,
)


@dataclass
class MigratedDocRecord:
    path: str
    concept_type: str
    patterns: list[str]
    topics_merged: int
    max_v1_version: int
    stripped_catchall: bool = False
    split_from: str | None = None


@dataclass
class MigrationReport:
    repo_root: str
    manifest_path: str
    bundle_dir: str
    dry_run: bool
    migrated_docs: list[MigratedDocRecord] = field(default_factory=list)
    skipped_docs: list[str] = field(default_factory=list)
    missing_docs: list[str] = field(default_factory=list)
    needs_patterns: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    index_path: str | None = None
    log_path: str | None = None
    manifest_action: str = "unchanged"
    post_check_errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "repo_root": self.repo_root,
            "manifest_path": self.manifest_path,
            "bundle_dir": self.bundle_dir,
            "dry_run": self.dry_run,
            "migrated_docs": [asdict(item) for item in self.migrated_docs],
            "skipped_docs": self.skipped_docs,
            "missing_docs": self.missing_docs,
            "needs_patterns": self.needs_patterns,
            "warnings": self.warnings,
            "index_path": self.index_path,
            "log_path": self.log_path,
            "manifest_action": self.manifest_action,
            "post_check_errors": self.post_check_errors,
        }


def _dedupe_patterns(raw_patterns: list[Any], drop_catchall: bool) -> tuple[list[str], bool]:
    """Normalize, deduplicate, and optionally drop noisy v1 catch-all `*` patterns."""
    cleaned: list[str] = []
    seen: set[str] = set()
    stripped_catchall = False

    for pat in raw_patterns:
        if not isinstance(pat, str):
            continue
        norm = normalize_posix(pat)
        if not norm:
            continue
        if drop_catchall and norm in ("*", "**", "**/*"):
            stripped_catchall = True
            continue
        if norm not in seen:
            seen.add(norm)
            cleaned.append(norm)

    return cleaned, stripped_catchall


def _infer_bundle_dir(tracked_entries: list[dict[str, Any]]) -> str:
    """Choose the best default OKF bundle directory based on v1 tracked file paths."""
    dir_counts: dict[str, int] = {}
    for entry in tracked_entries:
        raw_path = entry.get("path")
        if not isinstance(raw_path, str) or not raw_path.strip():
            continue
        norm = normalize_posix(raw_path)
        parts = norm.split("/")
        if len(parts) > 1:
            top_dir = parts[0]
            dir_counts[top_dir] = dir_counts.get(top_dir, 0) + 1

    if dir_counts:
        # Pick the most common top-level doc directory (e.g. "docs" or "knowledge")
        return sorted(dir_counts.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
    return "docs"


def _extract_h2_sections(body: str) -> list[tuple[str, str]]:
    """Split Markdown body into (h2_heading, section_markdown) tuples."""
    lines = body.replace("\r\n", "\n").splitlines()
    sections: list[tuple[str, list[str]]] = []
    current_heading: str | None = None
    current_lines: list[str] = []

    for line in lines:
        if line.startswith("## "):
            if current_heading is not None:
                sections.append((current_heading, current_lines))
            current_heading = line[3:].strip()
            current_lines = [line]
        elif current_heading is not None:
            current_lines.append(line)

    if current_heading is not None:
        sections.append((current_heading, current_lines))

    return [(heading, "\n".join(sec_lines).strip() + "\n") for heading, sec_lines in sections]


def _pick_topic_description(topics: list[dict[str, Any]]) -> str | None:
    """Select a meaningful non-generic description from v1 topics if present."""
    for topic in topics:
        desc = topic.get("description")
        if not isinstance(desc, str):
            continue
        desc = desc.strip()
        if not desc:
            continue
        if desc.startswith(("Documentation section for ", "Subsection covering ", "General documentation for ")):
            continue
        return desc
    return None


def _max_topic_version(topics: list[dict[str, Any]]) -> int:
    versions: list[int] = []
    for topic in topics:
        ver = topic.get("version")
        if isinstance(ver, int):
            versions.append(ver)
    return max(versions) if versions else 1


def run_migration(
    repo_root: Path,
    manifest_path: Path | None = None,
    bundle_dir_rel: str | None = None,
    split_topics: bool = False,
    drop_catchall: bool = True,
    skip_readme: bool = False,
    actor: str = f"process:doc-auto-sync-migrator/{DOC_SYNC_VERSION}",
    stale_days: int | None = None,
    keep_manifest: bool = False,
    delete_manifest: bool = False,
    dry_run: bool = False,
) -> MigrationReport:
    """Migrate a v1 tracked_docs.json repository to OKF v0.3."""
    resolved_manifest = manifest_path.resolve() if manifest_path else find_legacy_manifest(repo_root)
    if resolved_manifest is None or not resolved_manifest.exists():
        raise FileNotFoundError(
            "No legacy tracked_docs.json manifest found. Pass --manifest <path> or use init_doc_tracking.py for new projects."
        )

    raw_manifest = json.loads(resolved_manifest.read_text(encoding="utf-8"))
    tracked_entries = raw_manifest.get("tracked_files", [])
    if not isinstance(tracked_entries, list):
        raise ValueError("Invalid v1 manifest: 'tracked_files' must be a list.")

    manifest_version = str(raw_manifest.get("version", "1.0.0"))
    chosen_bundle_rel = normalize_posix(bundle_dir_rel or _infer_bundle_dir(tracked_entries))
    bundle_dir = (repo_root / chosen_bundle_rel).resolve()

    try:
        manifest_rel = normalize_posix(resolved_manifest.relative_to(repo_root.resolve()))
    except ValueError:
        manifest_rel = normalize_posix(resolved_manifest)

    report = MigrationReport(
        repo_root=normalize_posix(repo_root),
        manifest_path=manifest_rel,
        bundle_dir=chosen_bundle_rel,
        dry_run=dry_run,
    )

    now_iso = utc_now_iso()
    stale_iso = utc_future_iso(stale_days) if stale_days and stale_days > 0 else None
    bundle_concepts: list[OKFDocument] = []

    for entry in tracked_entries:
        raw_path = entry.get("path")
        if not isinstance(raw_path, str) or not raw_path.strip():
            continue
        rel_path = normalize_posix(raw_path)
        abs_path = (repo_root / rel_path).resolve()

        if skip_readme and rel_path.lower() == "readme.md":
            report.skipped_docs.append(rel_path)
            continue

        if not abs_path.exists():
            report.missing_docs.append(rel_path)
            report.warnings.append(f"Tracked v1 file does not exist on disk: {rel_path}")
            continue

        topics = entry.get("topics", [])
        if not isinstance(topics, list):
            topics = []

        doc = load_okf_document(abs_path, repo_root)
        if doc.parse_errors:
            report.warnings.append(f"Skipping {rel_path} due to frontmatter parse error: {doc.parse_errors[0]}")
            report.skipped_docs.append(rel_path)
            continue

        # Optional --split-topics mode for monolithic files with multiple ## sections
        h2_sections = _extract_h2_sections(doc.body) if split_topics and len(topics) > 1 else []
        if split_topics and len(topics) > 1 and h2_sections:
            section_by_slug = {slugify(h): (h, content) for h, content in h2_sections}
            split_any = False

            for topic in topics:
                t_name = str(topic.get("name", "")).strip()
                t_id = str(topic.get("id", "")).strip() or slugify(t_name)
                # Match either full topic id or the part after "H1 - "
                short_name = t_name.split(" - ", 1)[-1].strip() if " - " in t_name else t_name
                matched_sec = (
                    section_by_slug.get(slugify(t_id))
                    or section_by_slug.get(slugify(short_name))
                )
                if not matched_sec:
                    continue

                heading, sec_body = matched_sec
                target_slug = slugify(t_id or heading)
                target_abs = (bundle_dir / f"{target_slug}.md").resolve()
                target_rel = normalize_posix(target_abs.relative_to(repo_root.resolve()))

                raw_pats = topic.get("match_patterns", [])
                patterns, stripped = _dedupe_patterns(
                    raw_pats if isinstance(raw_pats, list) else [], drop_catchall=drop_catchall
                )
                if not patterns:
                    patterns = infer_local_code_patterns(sec_body, repo_root)

                existing_fm: dict[str, Any] = {}
                if target_abs.exists():
                    existing_doc = load_okf_document(target_abs, repo_root)
                    if existing_doc.frontmatter:
                        existing_fm = dict(existing_doc.frontmatter)

                fm = dict(existing_fm)
                fm.setdefault("type", infer_concept_type(target_rel))
                fm.setdefault("title", heading)
                desc = _pick_topic_description([topic])
                if desc and "description" not in fm:
                    fm["description"] = desc
                fm.setdefault("status", "stable")
                if stale_iso and "stale_after" not in fm:
                    fm["stale_after"] = stale_iso
                fm["generated"] = {"by": actor, "at": now_iso}

                existing_pats = fm.get("x-doc-sync-patterns", [])
                merged_pats, _ = _dedupe_patterns(
                    (existing_pats if isinstance(existing_pats, list) else []) + patterns,
                    drop_catchall=drop_catchall,
                )
                fm["x-doc-sync-patterns"] = merged_pats
                fm["x-doc-sync-migrated-from"] = {
                    "format": "doc-auto-sync-v1",
                    "manifest_version": manifest_version,
                    "source_doc": rel_path,
                    "topic_id": t_id,
                    "v1_version": int(topic.get("version", 1)) if isinstance(topic.get("version"), int) else 1,
                }

                # Promote H2 section heading to H1 in the new standalone OKF concept
                promoted_body = re.sub(r"^## ", "# ", sec_body, count=1)
                if not dry_run:
                    write_markdown_with_frontmatter(target_abs, fm, promoted_body)

                split_any = True
                if not merged_pats:
                    report.needs_patterns.append(target_rel)
                if stripped:
                    report.warnings.append(
                        f"Dropped broad v1 '*' wildcard on split concept '{target_rel}'."
                    )

                rec = MigratedDocRecord(
                    path=target_rel,
                    concept_type=str(fm["type"]),
                    patterns=merged_pats,
                    topics_merged=1,
                    max_v1_version=int(topic.get("version", 1)) if isinstance(topic.get("version"), int) else 1,
                    stripped_catchall=stripped,
                    split_from=rel_path,
                )
                report.migrated_docs.append(rec)
                bundle_concepts.append(
                    OKFDocument(rel_path=target_rel, abs_path=target_abs, frontmatter=fm, body=promoted_body)
                )

            if split_any:
                continue

        # Default: in-place frontmatter merge (preserves all existing keys and document links)
        all_raw_patterns: list[Any] = []
        for topic in topics:
            pats = topic.get("match_patterns", [])
            if isinstance(pats, list):
                all_raw_patterns.extend(pats)

        patterns, stripped = _dedupe_patterns(all_raw_patterns, drop_catchall=drop_catchall)
        if not patterns:
            patterns = infer_local_code_patterns(doc.body, repo_root)

        fm = dict(doc.frontmatter) if doc.frontmatter else {}
        if not isinstance(fm.get("type"), str) or not str(fm.get("type")).strip():
            fm["type"] = infer_concept_type(rel_path)
        if "title" not in fm:
            fm["title"] = extract_title_from_markdown(doc.body, abs_path.stem)
        desc = _pick_topic_description(topics)
        if desc and "description" not in fm:
            fm["description"] = desc
        fm.setdefault("status", "stable")
        if stale_iso and "stale_after" not in fm:
            fm["stale_after"] = stale_iso
        fm["generated"] = {"by": actor, "at": now_iso}

        existing_pats = fm.get("x-doc-sync-patterns", [])
        merged_pats, _ = _dedupe_patterns(
            (existing_pats if isinstance(existing_pats, list) else []) + patterns,
            drop_catchall=drop_catchall,
        )
        fm["x-doc-sync-patterns"] = merged_pats

        max_ver = _max_topic_version(topics)
        fm["x-doc-sync-migrated-from"] = {
            "format": "doc-auto-sync-v1",
            "manifest_version": manifest_version,
            "topics_merged": len(topics),
            "max_topic_version": max_ver,
        }

        if not dry_run:
            write_markdown_with_frontmatter(abs_path, fm, doc.body)

        if not merged_pats:
            report.needs_patterns.append(rel_path)
        if stripped:
            report.warnings.append(
                f"Dropped noisy v1 '*' catch-all pattern from '{rel_path}'. Refine `x-doc-sync-patterns` with specific globs."
            )

        report.migrated_docs.append(
            MigratedDocRecord(
                path=rel_path,
                concept_type=str(fm["type"]),
                patterns=merged_pats,
                topics_merged=len(topics),
                max_v1_version=max_ver,
                stripped_catchall=stripped,
            )
        )
        bundle_concepts.append(
            OKFDocument(rel_path=rel_path, abs_path=abs_path, frontmatter=fm, body=doc.body)
        )

    # Also retain any already-existing OKF concepts inside bundle_dir when regenerating index.md
    if bundle_dir.exists():
        existing_paths = {c.abs_path.resolve() for c in bundle_concepts}
        for md_file in sorted(bundle_dir.rglob("*.md")):
            if md_file.name in ("index.md", "log.md"):
                continue
            resolved_md = md_file.resolve()
            if resolved_md in existing_paths:
                continue
            existing_doc = load_okf_document(resolved_md, repo_root)
            if existing_doc.is_okf_concept:
                bundle_concepts.append(existing_doc)

    index_path = bundle_dir / "index.md"
    log_path = bundle_dir / "log.md"
    report.index_path = normalize_posix(index_path.relative_to(repo_root.resolve()))
    report.log_path = normalize_posix(log_path.relative_to(repo_root.resolve()))

    if not dry_run:
        bundle_dir.mkdir(parents=True, exist_ok=True)
        index_path.write_text(render_index_md(bundle_dir, repo_root, bundle_concepts), encoding="utf-8")
        append_log_entry(
            log_path,
            f"**Migrate**: Upgraded `{len(report.migrated_docs)}` document(s) from doc-auto-sync v1 (`{manifest_rel}`) to OKF v0.3.",
        )

        if delete_manifest:
            resolved_manifest.unlink(missing_ok=True)
            report.manifest_action = "deleted"
        elif keep_manifest:
            report.manifest_action = "kept"
        else:
            backup_path = resolved_manifest.with_name("tracked_docs.v1.bak.json")
            shutil.move(str(resolved_manifest), str(backup_path))
            try:
                backup_rel = normalize_posix(backup_path.relative_to(repo_root.resolve()))
            except ValueError:
                backup_rel = normalize_posix(backup_path)
            report.manifest_action = f"archived:{backup_rel}"

        # Run post-migration OKF conformance self-check
        post_check = run_sync_check(repo_root, audit_all=True, allow_legacy=False)
        report.post_check_errors = [
            f"[{i.path}] {i.message}"
            for i in post_check.conformance_issues
            if i.severity == "error"
        ]
    else:
        if delete_manifest:
            report.manifest_action = "would-delete"
        elif keep_manifest:
            report.manifest_action = "would-keep"
        else:
            report.manifest_action = "would-archive:tracked_docs.v1.bak.json"

    return report


def print_human_report(report: MigrationReport) -> None:
    b = Colors.bold()
    r = Colors.reset()
    c = Colors.cyan()
    g = Colors.green()
    y = Colors.yellow()
    red = Colors.red()
    d = Colors.dim()

    prefix = "[DRY RUN] " if report.dry_run else ""
    print(f"\n{b}{c}{prefix}doc-auto-sync v1 -> OKF v0.3 Migration{r}")
    print(f"  Source manifest: {report.manifest_path}")
    print(f"  OKF bundle dir:  {report.bundle_dir}")
    print(f"  Manifest action: {report.manifest_action}\n")

    if report.migrated_docs:
        print(f"{g}✔ Migrated concepts ({len(report.migrated_docs)}):{r}")
        for doc in report.migrated_docs:
            pats = ", ".join(doc.patterns) if doc.patterns else "(none - set x-doc-sync-patterns)"
            split_note = f" [split from {doc.split_from}]" if doc.split_from else ""
            print(
                f"  • {b}{doc.path}{r} (`{doc.concept_type}`){split_note}\n"
                f"    {d}Patterns: {pats} | Merged v1 topics: {doc.topics_merged} (max v{doc.max_v1_version}){r}"
            )
        print()

    if report.skipped_docs:
        print(f"{d}• Skipped ({len(report.skipped_docs)}): {', '.join(report.skipped_docs)}{r}\n")

    if report.warnings:
        print(f"{y}⚠ Warnings ({len(report.warnings)}):{r}")
        for warn in report.warnings:
            print(f"  • {warn}")
        print()

    if report.needs_patterns:
        print(f"{y}⚠ Follow-up needed - empty `x-doc-sync-patterns` ({len(report.needs_patterns)}):{r}")
        for path in report.needs_patterns:
            print(f"  • {path}")
        print()

    print(f"{g}✔ Bundle index:{r} {report.index_path}")
    print(f"{g}✔ Knowledge log:{r} {report.log_path}")

    if not report.dry_run:
        if report.post_check_errors:
            print(f"\n{red}✖ Post-migration OKF conformance errors ({len(report.post_check_errors)}):{r}")
            for err in report.post_check_errors:
                print(f"  • {err}")
        else:
            print(f"\n{g}✔ Post-migration OKF v0.3 validation passed with 0 errors!{r}")

    print()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Migrate a doc-auto-sync v1 repository (tracked_docs.json) to OKF v0.3."
    )
    parser.add_argument(
        "--repo",
        default=None,
        help="Path to repository root (default: auto-detected from git).",
    )
    parser.add_argument(
        "--manifest",
        default=None,
        help="Explicit path to legacy tracked_docs.json (default: auto-detected).",
    )
    parser.add_argument(
        "--bundle-dir",
        default=None,
        help="Directory for index.md, log.md, and split concepts (default: inferred from manifest).",
    )
    parser.add_argument(
        "--split-topics",
        action="store_true",
        help="Split multi-topic Markdown docs into separate atomic OKF concept files under --bundle-dir.",
    )
    parser.add_argument(
        "--keep-catchall",
        action="store_true",
        help="Keep noisy v1 '*' catch-all patterns instead of stripping them.",
    )
    parser.add_argument(
        "--skip-readme",
        action="store_true",
        help="Do not inject YAML frontmatter into root README.md (useful for GitHub README rendering).",
    )
    parser.add_argument(
        "--actor",
        default=f"process:doc-auto-sync-migrator/{DOC_SYNC_VERSION}",
        help="OKF actor string recorded in generated.by.",
    )
    parser.add_argument(
        "--stale-days",
        type=int,
        default=None,
        help="Optional freshness review window in days to populate stale_after.",
    )
    manifest_group = parser.add_mutually_exclusive_group()
    manifest_group.add_argument(
        "--keep-manifest",
        action="store_true",
        help="Keep tracked_docs.json untouched instead of archiving it.",
    )
    manifest_group.add_argument(
        "--delete-manifest",
        action="store_true",
        help="Delete tracked_docs.json after successful migration instead of archiving it.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview migration plan without modifying any files.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Emit machine-readable JSON migration report.",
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
    manifest_arg = Path(args.manifest) if args.manifest else None

    try:
        report = run_migration(
            repo_root=repo_root,
            manifest_path=manifest_arg,
            bundle_dir_rel=args.bundle_dir,
            split_topics=args.split_topics,
            drop_catchall=not args.keep_catchall,
            skip_readme=args.skip_readme,
            actor=args.actor,
            stale_days=args.stale_days,
            keep_manifest=args.keep_manifest,
            delete_manifest=args.delete_manifest,
            dry_run=args.dry_run,
        )
    except (FileNotFoundError, ValueError, json.JSONDecodeError) as exc:
        if args.as_json:
            print(json.dumps({"error": str(exc)}, indent=2))
        else:
            print(f"{Colors.red()}✖ Migration failed: {exc}{Colors.reset()}", file=sys.stderr)
        return 1

    if args.as_json:
        print(json.dumps(report.to_dict(), indent=2, ensure_ascii=False))
    else:
        print_human_report(report)

    return 1 if report.post_check_errors else 0


if __name__ == "__main__":
    sys.exit(main())
