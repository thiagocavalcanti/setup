#!/usr/bin/env python3
"""
doc_sync_core.py: Shared zero-dependency core library for doc-auto-sync (OKF v0.3 native).

Provides:
- Cross-platform terminal and path normalization utilities
- Deterministic POSIX glob matching (supporting **, *, ?, [], and !negation)
- Pure-stdlib YAML frontmatter parser and round-trip serializer preserving unknown keys
- OKF v0.3 conformance, freshness (stale_after), provenance (sources/generated/verified),
  trust tier derivation, link integrity, and index.md/log.md helpers
- Git diff helpers for staged, working-tree, and PR/base-ref comparisons
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

OKF_SPEC_VERSION = "0.3"
DOC_SYNC_VERSION = "2.0.0"

RESERVED_OKF_FILES = {"index.md", "log.md"}

DEFAULT_IGNORE_DIRS = {
    ".git",
    ".agents",
    ".claude",
    ".github",
    ".venv",
    "venv",
    "node_modules",
    "vendor",
    "dist",
    "build",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
}

DEFAULT_IGNORE_FILENAMES = {
    "AGENTS.md",
    "CLAUDE.md",
    "CHANGELOG.md",
    "LICENSE.md",
    "CODE_OF_CONDUCT.md",
    "CONTRIBUTING.md",
    "SECURITY.md",
    "OPINIONS.md",
    "VOICE.md",
    "SKILL.md",
}

VALID_LIFECYCLE_STATUSES = {"draft", "stable", "deprecated"}

# Ordered canonical keys for clean OKF v0.3 YAML frontmatter emission.
# Unknown keys and x-* extensions are always preserved after these keys.
OKF_KEY_ORDER = [
    "okf_version",
    "type",
    "title",
    "description",
    "tags",
    "license",
    "resource",
    "status",
    "superseded_by",
    "stale_after",
    "sources",
    "generated",
    "verified",
    "x-doc-sync-patterns",
    "x-doc-sync-migrated-from",
]

RFC3339_UTC_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$"
)

ACTOR_RE = re.compile(
    r"^(?:(?:human|process|team|agent):[a-z0-9._/@:-]+|[a-z0-9][a-z0-9._-]*/[a-z0-9._-]+)$"
)

FENCED_CODE_RE = re.compile(r"(?ms)^(`{3,}|~{3,})[^\n]*\n.*?^\1[ \t]*$")
INLINE_CODE_RE = re.compile(r"`[^`\n]+`")
MD_LINK_RE = re.compile(r"(?<!\!)\[[^\]]*\]\(([^)]+)\)")


class Colors:
    """ANSI color palette with automatic TTY / NO_COLOR handling."""

    enabled: bool = True

    @classmethod
    def configure(cls, force_disable: bool = False) -> None:
        no_color = os.environ.get("NO_COLOR") is not None
        is_tty = hasattr(sys.stdout, "isatty") and sys.stdout.isatty()
        cls.enabled = (not force_disable) and (not no_color) and is_tty

    @classmethod
    def _c(cls, code: str) -> str:
        return code if cls.enabled else ""

    @classmethod
    def reset(cls) -> str:
        return cls._c("\033[0m")

    @classmethod
    def bold(cls) -> str:
        return cls._c("\033[1m")

    @classmethod
    def dim(cls) -> str:
        return cls._c("\033[2m")

    @classmethod
    def blue(cls) -> str:
        return cls._c("\033[34m")

    @classmethod
    def cyan(cls) -> str:
        return cls._c("\033[36m")

    @classmethod
    def green(cls) -> str:
        return cls._c("\033[32m")

    @classmethod
    def yellow(cls) -> str:
        return cls._c("\033[33m")

    @classmethod
    def red(cls) -> str:
        return cls._c("\033[31m")

    @classmethod
    def magenta(cls) -> str:
        return cls._c("\033[35m")


def configure_terminal(no_color: bool = False) -> None:
    """Configure UTF-8 output and ANSI colors across macOS, Linux, and Windows."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
            except Exception:
                pass
    if sys.platform == "win32" and not no_color:
        # Enable VT100 processing on modern Windows terminals without spawning shells.
        try:
            import ctypes

            kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
            handle = kernel32.GetStdHandle(-11)  # STD_OUTPUT_HANDLE
            mode = ctypes.c_ulong()
            if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
                kernel32.SetConsoleMode(handle, mode.value | 0x0004)
        except Exception:
            pass
    Colors.configure(force_disable=no_color)


def normalize_posix(path: str | Path) -> str:
    """Normalize a path string to forward-slash relative POSIX form."""
    text = str(path).replace("\\", "/").strip()
    while text.startswith("./"):
        text = text[2:]
    return text.rstrip("/") if text != "/" else "/"


def slugify(text: str) -> str:
    """Create a URL- and filename-safe lowercase kebab-case slug."""
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "-", text.strip().lower()).strip("-")
    return cleaned or "concept"


def utc_now() -> datetime:
    """Return current timezone-aware UTC datetime."""
    return datetime.now(timezone.utc)


def utc_now_iso() -> str:
    """Return current UTC timestamp formatted as RFC 3339 with Z suffix."""
    return utc_now().strftime("%Y-%m-%dT%H:%M:%SZ")


def utc_future_iso(days: int) -> str:
    """Return a future UTC timestamp offset by the given number of days."""
    target = utc_now() + timedelta(days=days)
    return target.strftime("%Y-%m-%dT%H:%M:%SZ")


def is_valid_rfc3339_utc(value: Any) -> bool:
    """Return True if value is a valid RFC 3339 timestamp with explicit UTC offset."""
    if not isinstance(value, str) or not RFC3339_UTC_RE.match(value.strip()):
        return False
    return parse_rfc3339(value) is not None


def parse_rfc3339(value: Any) -> datetime | None:
    """Parse an RFC 3339 datetime string with explicit timezone offset into UTC datetime."""
    if not isinstance(value, str):
        return None
    raw = value.strip()
    if not RFC3339_UTC_RE.match(raw):
        return None
    iso_str = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
    try:
        dt = datetime.fromisoformat(iso_str)
        if dt.tzinfo is None:
            return None
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


def is_valid_actor(value: Any) -> bool:
    """Validate OKF v0.3 actor strings (human:<id>, process:<id>, agent:<id>, or tool/version)."""
    if not isinstance(value, str):
        return False
    return bool(ACTOR_RE.match(value.strip()))


# ---------------------------------------------------------------------------
# Deterministic POSIX Glob Matcher (supports **, *, ?, [...], and !negation)
# ---------------------------------------------------------------------------


def _compile_glob_to_regex(pattern: str) -> re.Pattern[str]:
    """Compile a POSIX glob pattern supporting ** into an anchored regex."""
    pat = normalize_posix(pattern)
    if pattern.replace("\\", "/").endswith("/"):
        pat = f"{pat}/**" if pat else "**"

    i = 0
    n = len(pat)
    out: list[str] = ["^"]

    while i < n:
        ch = pat[i]
        if ch == "*":
            if i + 1 < n and pat[i + 1] == "*":
                # Handle ** with optional surrounding slashes
                prev_is_slash = i == 0 or pat[i - 1] == "/"
                next_is_slash = (i + 2 < n and pat[i + 2] == "/")
                at_end = (i + 2 == n)
                if prev_is_slash and next_is_slash:
                    # Match zero or more directories: e.g. a/**/b -> a/(?:.+/)?b
                    out.append("(?:.+/)?")
                    i += 3
                elif prev_is_slash and at_end:
                    # Match everything beneath current prefix
                    out.append(".*")
                    i += 2
                else:
                    out.append(".*")
                    i += 2
            else:
                out.append("[^/]*")
                i += 1
        elif ch == "?":
            out.append("[^/]")
            i += 1
        elif ch == "[":
            j = i + 1
            if j < n and pat[j] in ("!", "^"):
                j += 1
            if j < n and pat[j] == "]":
                j += 1
            while j < n and pat[j] != "]":
                j += 1
            if j >= n:
                out.append(r"\[")
                i += 1
            else:
                content = pat[i + 1 : j]
                if content.startswith("!"):
                    content = "^" + content[1:]
                out.append(f"[{content}]")
                i = j + 1
        else:
            out.append(re.escape(ch))
            i += 1

    out.append("$")
    return re.compile("".join(out))


def match_glob(path: str, pattern: str) -> bool:
    """Return True if a normalized POSIX path matches a single positive glob pattern."""
    norm_path = normalize_posix(path)
    norm_pat = pattern.strip()
    if not norm_pat:
        return False
    return bool(_compile_glob_to_regex(norm_pat).match(norm_path))


def match_patterns(path: str, patterns: list[str]) -> list[str]:
    """Evaluate a path against a list of glob patterns (supporting !negation).

    Returns the list of positive patterns that matched (empty if unmatched or negated).
    """
    norm_path = normalize_posix(path)
    positives: list[str] = []
    negatives: list[str] = []

    for raw in patterns:
        if not isinstance(raw, str):
            continue
        pat = raw.strip()
        if not pat:
            continue
        if pat.startswith("!"):
            neg = pat[1:].strip()
            if neg:
                negatives.append(neg)
        else:
            positives.append(pat)

    matched = [p for p in positives if match_glob(norm_path, p)]
    if not matched:
        return []

    for neg in negatives:
        if match_glob(norm_path, neg):
            return []

    return matched


# ---------------------------------------------------------------------------
# Zero-Dependency YAML Frontmatter Parser & Serializer (OKF v0.3 compatible)
# ---------------------------------------------------------------------------


def _split_flow_items(inner: str) -> list[str]:
    """Split comma-separated items in a YAML flow sequence/mapping respecting quotes/nesting."""
    items: list[str] = []
    buf: list[str] = []
    quote: str | None = None
    depth = 0
    escaped = False

    for ch in inner:
        if escaped:
            buf.append(ch)
            escaped = False
            continue
        if ch == "\\" and quote == '"':
            buf.append(ch)
            escaped = True
            continue
        if quote:
            buf.append(ch)
            if ch == quote:
                quote = None
            continue
        if ch in ('"', "'"):
            quote = ch
            buf.append(ch)
        elif ch in ("[", "{"):
            depth += 1
            buf.append(ch)
        elif ch in ("]", "}"):
            depth = max(0, depth - 1)
            buf.append(ch)
        elif ch == "," and depth == 0:
            item = "".join(buf).strip()
            if item:
                items.append(item)
            buf = []
        else:
            buf.append(ch)

    tail = "".join(buf).strip()
    if tail:
        items.append(tail)
    return items


def _strip_inline_comment(value: str) -> str:
    """Strip an unquoted YAML inline comment (# preceded by whitespace)."""
    quote: str | None = None
    escaped = False
    for idx, ch in enumerate(value):
        if escaped:
            escaped = False
            continue
        if ch == "\\" and quote == '"':
            escaped = True
            continue
        if quote:
            if ch == quote:
                quote = None
            continue
        if ch in ('"', "'"):
            quote = ch
        elif ch == "#" and (idx == 0 or value[idx - 1].isspace()):
            return value[:idx].rstrip()
    return value.rstrip()


def _parse_scalar(raw: str) -> Any:
    """Parse a YAML scalar or inline flow collection while keeping timestamps as strings."""
    val = _strip_inline_comment(raw).strip()
    if not val:
        return ""

    # Double-quoted string
    if len(val) >= 2 and val[0] == '"' and val[-1] == '"':
        inner = val[1:-1]
        return (
            inner.replace(r"\"", '"')
            .replace(r"\n", "\n")
            .replace(r"\t", "\t")
            .replace(r"\\", "\\")
        )

    # Single-quoted string
    if len(val) >= 2 and val[0] == "'" and val[-1] == "'":
        return val[1:-1].replace("''", "'")

    # Flow sequence: [a, b, c]
    if val.startswith("[") and val.endswith("]"):
        inner = val[1:-1].strip()
        if not inner:
            return []
        return [_parse_scalar(item) for item in _split_flow_items(inner)]

    # Flow mapping: {k: v, k2: v2}
    if val.startswith("{") and val.endswith("}"):
        inner = val[1:-1].strip()
        result: dict[str, Any] = {}
        if not inner:
            return result
        for pair in _split_flow_items(inner):
            k, sep, v = _split_key_value(pair)
            if sep:
                result[k] = _parse_scalar(v)
        return result

    lower = val.lower()
    if lower in ("null", "~"):
        return None
    if lower == "true":
        return True
    if lower == "false":
        return False

    # Integers and floats (but never timestamps or version strings with dots)
    if re.fullmatch(r"-?\d+", val):
        return int(val)
    if re.fullmatch(r"-?\d+\.\d+", val):
        return float(val)

    return val


def _split_key_value(line: str) -> tuple[str, bool, str]:
    """Split a YAML `key: value` line safely, ignoring colons inside quotes or URLs."""
    quote: str | None = None
    escaped = False
    for idx, ch in enumerate(line):
        if escaped:
            escaped = False
            continue
        if ch == "\\" and quote == '"':
            escaped = True
            continue
        if quote:
            if ch == quote:
                quote = None
            continue
        if ch in ('"', "'"):
            quote = ch
        elif ch == ":":
            next_ch = line[idx + 1] if idx + 1 < len(line) else ""
            if next_ch == "" or next_ch.isspace():
                raw_key = line[:idx].strip()
                key = str(_parse_scalar(raw_key)) if raw_key and raw_key[0] in ('"', "'") else raw_key
                return key, True, line[idx + 1 :].strip()
    return "", False, ""


def _parse_yaml_block(
    lines: list[tuple[int, str]], start: int, min_indent: int
) -> tuple[Any, int]:
    """Recursively parse an indented YAML block (mapping or sequence)."""
    if start >= len(lines):
        return {}, start

    first_indent, first_content = lines[start]
    if first_indent < min_indent:
        return {}, start

    if first_content == "-" or first_content.startswith("- "):
        return _parse_yaml_sequence(lines, start, first_indent)
    return _parse_yaml_mapping(lines, start, first_indent)


def _parse_yaml_sequence(
    lines: list[tuple[int, str]], start: int, seq_indent: int
) -> tuple[list[Any], int]:
    """Parse a YAML block sequence starting at seq_indent."""
    items: list[Any] = []
    idx = start

    while idx < len(lines):
        indent, content = lines[idx]
        if indent < seq_indent:
            break
        if indent > seq_indent:
            # Unexpected extra indentation; stop sequence cleanly.
            break
        if not (content == "-" or content.startswith("- ")):
            break

        rest = content[1:].strip() if len(content) > 1 else ""
        idx += 1

        if not rest:
            # Nested block under bare '-'
            if idx < len(lines) and lines[idx][0] > seq_indent:
                child, idx = _parse_yaml_block(lines, idx, lines[idx][0])
                items.append(child)
            else:
                items.append(None)
            continue

        # Inline mapping item inside sequence: `- id: foo` followed by indented sibling keys
        key, is_kv, val_part = _split_key_value(rest)
        if is_kv and not rest.startswith(("[", "{", '"', "'")):
            item_map: dict[str, Any] = {}
            if val_part in ("|", ">", "|-", ">-"):
                block_text, idx = _parse_block_scalar(lines, idx, seq_indent + 1, val_part)
                item_map[key] = block_text
            elif val_part:
                item_map[key] = _parse_scalar(val_part)
            elif idx < len(lines) and lines[idx][0] > seq_indent + 2:
                child, idx = _parse_yaml_block(lines, idx, lines[idx][0])
                item_map[key] = child
            else:
                item_map[key] = None

            # Consume additional mapping keys aligned deeper than seq_indent
            if idx < len(lines) and lines[idx][0] > seq_indent:
                sub_indent = lines[idx][0]
                if not (lines[idx][1] == "-" or lines[idx][1].startswith("- ")):
                    extra_map, idx = _parse_yaml_mapping(lines, idx, sub_indent)
                    item_map.update(extra_map)
            items.append(item_map)
        else:
            items.append(_parse_scalar(rest))

    return items, idx


def _parse_block_scalar(
    lines: list[tuple[int, str]], start: int, min_indent: int, style: str
) -> tuple[str, int]:
    """Parse a YAML literal (|) or folded (>) block scalar."""
    collected: list[str] = []
    idx = start
    base_indent: int | None = None

    while idx < len(lines):
        indent, content = lines[idx]
        if indent < min_indent:
            break
        if base_indent is None:
            base_indent = indent
        extra = " " * max(0, indent - base_indent)
        collected.append(extra + content)
        idx += 1

    joiner = "\n" if style.startswith("|") else " "
    return joiner.join(collected), idx


def _parse_yaml_mapping(
    lines: list[tuple[int, str]], start: int, map_indent: int
) -> tuple[dict[str, Any], int]:
    """Parse a YAML block mapping starting at map_indent."""
    mapping: dict[str, Any] = {}
    idx = start

    while idx < len(lines):
        indent, content = lines[idx]
        if indent < map_indent:
            break
        if indent > map_indent:
            # Guard against infinite loops on malformed indentation
            break
        if content == "-" or content.startswith("- "):
            break

        key, is_kv, val_part = _split_key_value(content)
        if not is_kv:
            raise ValueError(f"Invalid YAML mapping line: {content!r}")
        idx += 1

        if val_part in ("|", ">", "|-", ">-"):
            block_text, idx = _parse_block_scalar(lines, idx, map_indent + 1, val_part)
            mapping[key] = block_text
        elif val_part != "":
            mapping[key] = _parse_scalar(val_part)
        else:
            # Nested block (note: YAML allows sequence at same indent under a key!)
            if idx < len(lines):
                next_indent, next_content = lines[idx]
                if next_indent > map_indent:
                    child, idx = _parse_yaml_block(lines, idx, next_indent)
                    mapping[key] = child
                elif next_indent == map_indent and (
                    next_content == "-" or next_content.startswith("- ")
                ):
                    child, idx = _parse_yaml_sequence(lines, idx, next_indent)
                    mapping[key] = child
                else:
                    mapping[key] = None
            else:
                mapping[key] = None

    return mapping, idx


def parse_frontmatter(text: str) -> tuple[dict[str, Any] | None, str, list[str]]:
    """Extract and parse YAML frontmatter from Markdown text.

    Returns:
        (frontmatter_dict_or_None, markdown_body, parse_errors)
    """
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    if normalized.startswith("\ufeff"):
        normalized = normalized[1:]

    raw_lines = normalized.split("\n")
    if not raw_lines or raw_lines[0].strip() != "---":
        return None, normalized, []

    closing_idx: int | None = None
    for idx in range(1, len(raw_lines)):
        stripped = raw_lines[idx].strip()
        if stripped in ("---", "..."):
            closing_idx = idx
            break

    if closing_idx is None:
        return None, normalized, ["Unclosed YAML frontmatter block (missing closing '---')."]

    fm_raw_lines = raw_lines[1:closing_idx]
    body = "\n".join(raw_lines[closing_idx + 1 :])
    if body.startswith("\n"):
        body = body[1:]

    parsed_lines: list[tuple[int, str]] = []
    for raw_line in fm_raw_lines:
        if not raw_line.strip() or raw_line.lstrip().startswith("#"):
            continue
        if "\t" in raw_line[: len(raw_line) - len(raw_line.lstrip())]:
            return None, body, ["Tabs are not allowed for YAML frontmatter indentation."]
        indent = len(raw_line) - len(raw_line.lstrip(" "))
        parsed_lines.append((indent, raw_line.strip()))

    if not parsed_lines:
        return {}, body, []

    try:
        data, consumed = _parse_yaml_mapping(parsed_lines, 0, parsed_lines[0][0])
        if consumed < len(parsed_lines):
            return (
                data,
                body,
                [f"Unexpected YAML syntax near: {parsed_lines[consumed][1]!r}"],
            )
        return data, body, []
    except ValueError as exc:
        return None, body, [str(exc)]


def _needs_yaml_quotes(value: str) -> bool:
    """Return True if a string scalar should be double-quoted in YAML output."""
    if value == "":
        return True
    if value.lower() in ("true", "false", "null", "~", "yes", "no", "on", "off"):
        return True
    if value[0] in ("-", "?", ":", "[", "]", "{", "}", "#", "&", "*", "!", "|", ">", "'", '"', "%", "@", "`", " "):
        return True
    if value[-1] == " ":
        return True
    if any(ch in value for ch in (": ", " #", "\n", "\t", '"')):
        return True
    if re.fullmatch(r"-?\d+(?:\.\d+)?", value):
        return True
    return False


def _format_scalar(value: Any) -> str:
    """Format a Python scalar into valid YAML 1.2."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    text = str(value)
    if _needs_yaml_quotes(text):
        escaped = (
            text.replace("\\", "\\\\")
            .replace('"', r"\"")
            .replace("\n", r"\n")
            .replace("\t", r"\t")
        )
        return f'"{escaped}"'
    return text


def _dump_yaml_lines(data: dict[str, Any], indent: int = 0) -> list[str]:
    """Serialize a mapping to clean YAML lines."""
    lines: list[str] = []
    prefix = " " * indent

    ordered_keys = [k for k in OKF_KEY_ORDER if k in data]
    remaining_keys = [k for k in data.keys() if k not in ordered_keys]
    all_keys = ordered_keys + remaining_keys

    for key in all_keys:
        val = data[key]
        if isinstance(val, dict):
            if not val:
                lines.append(f"{prefix}{key}: {{}}")
            else:
                lines.append(f"{prefix}{key}:")
                lines.extend(_dump_yaml_lines(val, indent + 2))
        elif isinstance(val, list):
            if not val:
                lines.append(f"{prefix}{key}: []")
            elif key == "tags" and all(not isinstance(item, (dict, list)) for item in val):
                formatted = ", ".join(_format_scalar(item) for item in val)
                lines.append(f"{prefix}{key}: [{formatted}]")
            else:
                lines.append(f"{prefix}{key}:")
                for item in val:
                    if isinstance(item, dict):
                        sub_lines = _dump_yaml_lines(item, indent + 4)
                        if sub_lines:
                            first = sub_lines[0].lstrip(" ")
                            lines.append(f"{prefix}  - {first}")
                            lines.extend(sub_lines[1:])
                        else:
                            lines.append(f"{prefix}  - {{}}")
                    elif isinstance(item, list):
                        formatted = ", ".join(_format_scalar(x) for x in item)
                        lines.append(f"{prefix}  - [{formatted}]")
                    else:
                        lines.append(f"{prefix}  - {_format_scalar(item)}")
        else:
            lines.append(f"{prefix}{key}: {_format_scalar(val)}")

    return lines


def dump_frontmatter(data: dict[str, Any]) -> str:
    """Serialize a frontmatter dictionary into a fenced YAML block."""
    body_lines = _dump_yaml_lines(data)
    return "---\n" + "\n".join(body_lines) + "\n---\n"


def write_markdown_with_frontmatter(
    path: Path, frontmatter: dict[str, Any], body: str
) -> None:
    """Write a Markdown document with OKF YAML frontmatter and normalized spacing."""
    fm_block = dump_frontmatter(frontmatter)
    clean_body = body.lstrip("\n")
    content = f"{fm_block}\n{clean_body}" if clean_body else fm_block
    if not content.endswith("\n"):
        content += "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


# ---------------------------------------------------------------------------
# OKF v0.3 Domain Models, Trust Tiers, Links & Repository Discovery
# ---------------------------------------------------------------------------


@dataclass
class OKFDocument:
    """Represents a parsed Markdown document inside a repository."""

    rel_path: str
    abs_path: Path
    frontmatter: dict[str, Any] | None
    body: str
    parse_errors: list[str] = field(default_factory=list)

    @property
    def filename(self) -> str:
        return self.abs_path.name

    @property
    def is_reserved(self) -> bool:
        return self.filename in RESERVED_OKF_FILES

    @property
    def is_okf_concept(self) -> bool:
        if self.is_reserved or self.frontmatter is None:
            return False
        doc_type = self.frontmatter.get("type")
        return isinstance(doc_type, str) and bool(doc_type.strip())

    @property
    def concept_type(self) -> str | None:
        if self.frontmatter is None:
            return None
        val = self.frontmatter.get("type")
        return val.strip() if isinstance(val, str) and val.strip() else None

    @property
    def title(self) -> str:
        if self.frontmatter and isinstance(self.frontmatter.get("title"), str):
            t = self.frontmatter["title"].strip()
            if t:
                return t
        for line in self.body.splitlines():
            stripped = line.strip()
            if stripped.startswith("# "):
                return stripped[2:].strip()
        return self.abs_path.stem

    @property
    def status(self) -> str | None:
        if self.frontmatter and isinstance(self.frontmatter.get("status"), str):
            return self.frontmatter["status"].strip().lower()
        return None

    def get_sync_patterns(self) -> list[str]:
        """Collect all sync glob patterns from x-doc-sync-patterns and local OKF sources."""
        if not self.frontmatter:
            return []

        patterns: list[str] = []
        raw_patterns = self.frontmatter.get("x-doc-sync-patterns")
        if isinstance(raw_patterns, list):
            for pat in raw_patterns:
                if isinstance(pat, str) and pat.strip():
                    patterns.append(pat.strip())
        elif isinstance(raw_patterns, str) and raw_patterns.strip():
            patterns.append(raw_patterns.strip())

        # Also extract local repository file paths from OKF standard `sources`
        sources = self.frontmatter.get("sources")
        if isinstance(sources, list):
            for src in sources:
                resource: str | None = None
                if isinstance(src, dict) and isinstance(src.get("resource"), str):
                    resource = src["resource"].strip()
                elif isinstance(src, str):
                    resource = src.strip()

                if not resource:
                    continue
                if "://" in resource:
                    # Handle file:// local references if used
                    if resource.startswith("file://"):
                        resource = resource[len("file://") :].lstrip("/")
                    else:
                        continue
                norm_res = normalize_posix(resource)
                if norm_res and not norm_res.endswith(".md"):
                    if norm_res not in patterns:
                        patterns.append(norm_res)

        return patterns


def derive_trust_tier(frontmatter: dict[str, Any] | None) -> str:
    """Derive OKF v0.3 trust tier: human-reviewed, machine-confirmed, or unverified.

    Per OKF v0.3, only verification events at or after generated.at count.
    """
    if not frontmatter:
        return "unverified"

    generated = frontmatter.get("generated")
    gen_at: datetime | None = None
    if isinstance(generated, dict):
        gen_at = parse_rfc3339(generated.get("at"))

    verified = frontmatter.get("verified")
    if not isinstance(verified, list) or not verified:
        return "unverified"

    has_machine = False
    for entry in verified:
        if not isinstance(entry, dict):
            continue
        by = entry.get("by")
        ver_at = parse_rfc3339(entry.get("at"))
        if not isinstance(by, str) or ver_at is None:
            continue
        if gen_at is not None and ver_at < gen_at:
            continue
        if by.startswith("human:"):
            return "human-reviewed"
        has_machine = True

    return "machine-confirmed" if has_machine else "unverified"


def extract_relative_md_links(body: str) -> list[str]:
    """Extract relative Markdown link targets, ignoring code blocks and external URLs."""
    cleaned = FENCED_CODE_RE.sub("", body)
    cleaned = INLINE_CODE_RE.sub("", cleaned)

    targets: list[str] = []
    for match in MD_LINK_RE.finditer(cleaned):
        raw_target = match.group(1).strip()
        if not raw_target:
            continue
        # Strip optional markdown link title: (path.md "title")
        target = raw_target.split()[0].strip("<>")
        if not target or target.startswith("#"):
            continue
        if re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", target):
            # External URI (http:, https:, mailto:, etc.)
            continue
        target_no_frag = target.split("#", 1)[0].split("?", 1)[0]
        if target_no_frag:
            targets.append(target_no_frag)
    return targets


def validate_okf_document(
    doc: OKFDocument, repo_root: Path, require_okf: bool = False
) -> tuple[list[str], list[str]]:
    """Validate an OKF v0.3 document, returning (errors, warnings)."""
    errors: list[str] = []
    warnings: list[str] = []

    if doc.parse_errors:
        errors.extend(doc.parse_errors)
        return errors, warnings

    if doc.frontmatter is None:
        if require_okf and not doc.is_reserved:
            errors.append("Missing YAML frontmatter with required 'type' field.")
        return errors, warnings

    fm = doc.frontmatter

    # Required `type` on non-reserved concepts
    if not doc.is_reserved:
        doc_type = fm.get("type")
        if not isinstance(doc_type, str) or not doc_type.strip():
            errors.append("OKF v0.3 requires a non-empty string 'type' field in frontmatter.")

    # Lifecycle status validation
    status = fm.get("status")
    if status is not None:
        if not isinstance(status, str) or status.lower() not in VALID_LIFECYCLE_STATUSES:
            warnings.append(
                f"Unrecognized lifecycle status {status!r} (expected one of: draft, stable, deprecated)."
            )
        elif status.lower() == "deprecated" and not fm.get("superseded_by"):
            warnings.append("Deprecated concept is missing 'superseded_by' pointer.")

    # Freshness timestamp validation
    if "stale_after" in fm and fm["stale_after"] is not None:
        if not is_valid_rfc3339_utc(fm["stale_after"]):
            errors.append(
                f"Invalid 'stale_after' timestamp {fm['stale_after']!r} (OKF v0.3 requires RFC 3339 with UTC offset, e.g. 2026-12-31T00:00:00Z)."
            )

    # Provenance: generated
    generated = fm.get("generated")
    if generated is not None:
        if not isinstance(generated, dict):
            errors.append("'generated' must be a mapping with 'by' and 'at'.")
        else:
            if "at" in generated and not is_valid_rfc3339_utc(generated["at"]):
                errors.append(
                    f"Invalid 'generated.at' timestamp {generated['at']!r} (requires RFC 3339 with UTC offset)."
                )
            if "by" in generated and not is_valid_actor(generated["by"]):
                warnings.append(
                    f"Non-standard actor format in 'generated.by': {generated['by']!r} (expected human:<id>, process:<id>, agent:<name>/<ver>, or <tool>/<ver>)."
                )

    # Provenance: verified
    verified = fm.get("verified")
    if verified is not None:
        if not isinstance(verified, list):
            errors.append("'verified' must be a list of verification events.")
        else:
            for idx, entry in enumerate(verified):
                if not isinstance(entry, dict):
                    errors.append(f"'verified[{idx}]' must be a mapping with 'by' and 'at'.")
                    continue
                if "at" not in entry or not is_valid_rfc3339_utc(entry.get("at")):
                    errors.append(
                        f"Invalid 'verified[{idx}].at' timestamp {entry.get('at')!r} (requires RFC 3339 with UTC offset)."
                    )
                if "by" not in entry or not is_valid_actor(entry.get("by")):
                    warnings.append(
                        f"Non-standard actor format in 'verified[{idx}].by': {entry.get('by')!r}."
                    )

    # Provenance: sources
    sources = fm.get("sources")
    if sources is not None:
        if not isinstance(sources, list):
            errors.append("'sources' must be a list.")
        else:
            for idx, src in enumerate(sources):
                if isinstance(src, dict) and src.get("last_modified") is not None:
                    if not is_valid_rfc3339_utc(src["last_modified"]):
                        errors.append(
                            f"Invalid 'sources[{idx}].last_modified' timestamp {src['last_modified']!r}."
                        )

    # Relative link integrity check
    for rel_target in extract_relative_md_links(doc.body):
        resolved = (doc.abs_path.parent / rel_target).resolve()
        if not resolved.exists():
            # Also try relative to repo root for root-style links
            root_resolved = (repo_root / rel_target.lstrip("/")).resolve()
            if not root_resolved.exists():
                errors.append(f"Broken relative link: {rel_target}")

    return errors, warnings


def should_ignore_path(rel_posix: str, extra_ignore_dirs: set[str] | None = None) -> bool:
    """Return True if a relative POSIX path should be skipped during scanning."""
    parts = rel_posix.split("/")
    ignore_dirs = DEFAULT_IGNORE_DIRS | (extra_ignore_dirs or set())
    for part in parts[:-1]:
        if part in ignore_dirs or (part.startswith(".") and part not in (".", "..")):
            return True
    filename = parts[-1]
    if filename in DEFAULT_IGNORE_FILENAMES:
        return True
    return False


def discover_markdown_files(
    repo_root: Path, docs_dirs: list[str] | None = None
) -> list[Path]:
    """Find non-ignored Markdown files under docs_dirs (or the whole repository)."""
    roots: list[Path] = []
    if docs_dirs:
        for d in docs_dirs:
            candidate = (repo_root / d).resolve()
            if candidate.exists():
                roots.append(candidate)
    else:
        roots.append(repo_root.resolve())

    found: list[Path] = []
    seen: set[Path] = set()

    for scan_root in roots:
        if scan_root.is_file() and scan_root.suffix.lower() == ".md":
            if scan_root not in seen:
                seen.add(scan_root)
                found.append(scan_root)
            continue

        for dirpath, dirnames, filenames in os.walk(scan_root):
            dirnames[:] = sorted(
                d
                for d in dirnames
                if d not in DEFAULT_IGNORE_DIRS and not d.startswith(".")
            )
            for fname in sorted(filenames):
                if not fname.lower().endswith(".md"):
                    continue
                abs_p = (Path(dirpath) / fname).resolve()
                try:
                    rel_posix = normalize_posix(abs_p.relative_to(repo_root.resolve()))
                except ValueError:
                    continue
                if fname in DEFAULT_IGNORE_FILENAMES:
                    continue
                if abs_p not in seen:
                    seen.add(abs_p)
                    found.append(abs_p)

    return sorted(found, key=lambda p: normalize_posix(p.relative_to(repo_root.resolve())))


def load_okf_document(abs_path: Path, repo_root: Path) -> OKFDocument:
    """Load and parse a single Markdown file into an OKFDocument."""
    rel_posix = normalize_posix(abs_path.resolve().relative_to(repo_root.resolve()))
    try:
        content = abs_path.read_text(encoding="utf-8")
    except OSError as exc:
        return OKFDocument(
            rel_path=rel_posix,
            abs_path=abs_path.resolve(),
            frontmatter=None,
            body="",
            parse_errors=[f"Failed to read file: {exc}"],
        )

    fm, body, errors = parse_frontmatter(content)
    return OKFDocument(
        rel_path=rel_posix,
        abs_path=abs_path.resolve(),
        frontmatter=fm,
        body=body,
        parse_errors=errors,
    )


def infer_concept_type(rel_path: str) -> str:
    """Infer a sensible OKF concept type from a document's path/filename."""
    lower = rel_path.lower()
    heuristics = [
        (("architecture", "arch", "system-design", "design"), "Architecture"),
        (("api", "endpoint", "routes", "graphql", "rest"), "API"),
        (("runbook", "playbook", "incident", "ops"), "Runbook"),
        (("adr", "decision", "rfc"), "Decision"),
        (("metric", "kpi", "analytics"), "Metric"),
        (("schema", "table", "model", "database", "db"), "Schema"),
        (("policy", "security", "compliance"), "Policy"),
        (("setup", "install", "onboarding", "getting-started"), "Guide"),
    ]
    for keywords, concept_type in heuristics:
        if any(kw in lower for kw in keywords):
            return concept_type
    return "Guide"


def extract_title_from_markdown(body: str, fallback_stem: str) -> str:
    """Extract the first H1 heading from Markdown, or humanize the filename."""
    for line in body.splitlines():
        stripped = line.strip()
        if stripped.startswith("# "):
            return stripped[2:].strip()
    return fallback_stem.replace("-", " ").replace("_", " ").title()


def infer_local_code_patterns(body: str, repo_root: Path) -> list[str]:
    """Scan Markdown body for backticked local file/dir paths that exist in the repo.

    Never returns wildcard '*'; returns only grounded repo paths.
    """
    candidates: list[str] = []
    seen: set[str] = set()

    for match in re.finditer(r"`([A-Za-z0-9_./\\-]+)`", body):
        raw = normalize_posix(match.group(1))
        if not raw or raw.startswith("-") or "/" not in raw and "." not in raw:
            continue
        if raw.lower().endswith(".md"):
            continue
        target = (repo_root / raw).resolve()
        try:
            rel = normalize_posix(target.relative_to(repo_root.resolve()))
        except ValueError:
            continue
        if not target.exists():
            continue
        pattern = f"{rel}/**" if target.is_dir() else rel
        if pattern not in seen:
            seen.add(pattern)
            candidates.append(pattern)

    return candidates


def render_index_md(
    bundle_dir: Path,
    repo_root: Path,
    concepts: list[OKFDocument],
    title: str | None = None,
    description: str | None = None,
) -> str:
    """Render an OKF v0.3 index.md listing all concepts with relative links."""
    bundle_name = bundle_dir.name if bundle_dir != repo_root else repo_root.name
    fm: dict[str, Any] = {
        "okf_version": OKF_SPEC_VERSION,
        "title": title or f"{bundle_name.replace('-', ' ').replace('_', ' ').title()} Knowledge Index",
        "description": description
        or "OKF v0.3 knowledge bundle index synchronized with codebase changes via doc-auto-sync.",
    }

    lines = [
        dump_frontmatter(fm).rstrip("\n"),
        "",
        f"# {fm['title']}",
        "",
        "This index lists the OKF concepts maintained in this knowledge bundle.",
        "",
        "## Concepts",
        "",
    ]

    for doc in sorted(concepts, key=lambda d: d.rel_path):
        rel_link = normalize_posix(os.path.relpath(doc.abs_path, bundle_dir))
        doc_type = doc.concept_type or "Concept"
        desc = ""
        if doc.frontmatter and isinstance(doc.frontmatter.get("description"), str):
            desc_val = doc.frontmatter["description"].strip()
            if desc_val:
                desc = f" - {desc_val}"
        lines.append(f"- [{doc.title}]({rel_link}) (`{doc_type}`){desc}")

    lines.append("")
    lines.append("## Changelog")
    lines.append("")
    lines.append("- [Knowledge Log](log.md)")
    lines.append("")
    return "\n".join(lines)


def append_log_entry(log_path: Path, entry_text: str, date_str: str | None = None) -> None:
    """Insert a newest-first entry into an OKF v0.3 log.md under `## YYYY-MM-DD`."""
    today = date_str or utc_now().strftime("%Y-%m-%d")
    heading = f"## {today}"
    bullet = f"- {entry_text}"

    if not log_path.exists():
        content = (
            "# Knowledge Log\n\n"
            "Chronological record of documentation updates synchronized with code changes.\n\n"
            f"{heading}\n\n"
            f"{bullet}\n"
        )
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_path.write_text(content, encoding="utf-8")
        return

    existing = log_path.read_text(encoding="utf-8").replace("\r\n", "\n")
    if bullet in existing:
        return

    lines = existing.splitlines()
    # If today's heading already exists, insert bullet right under it
    for idx, line in enumerate(lines):
        if line.strip() == heading:
            insert_at = idx + 1
            if insert_at < len(lines) and lines[insert_at].strip() == "":
                insert_at += 1
            lines.insert(insert_at, bullet)
            log_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            return

    # Otherwise insert new date section before the first existing `## ` heading (newest-first)
    for idx, line in enumerate(lines):
        if line.startswith("## "):
            block = [heading, "", bullet, ""]
            lines[idx:idx] = block
            log_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            return

    # Fallback: append to end
    if lines and lines[-1].strip() != "":
        lines.append("")
    lines.extend([heading, "", bullet])
    log_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


# ---------------------------------------------------------------------------
# Git Helpers & Repository Root Resolution
# ---------------------------------------------------------------------------


def _run_git(args: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-c", "core.quotepath=false", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def resolve_repo_root(explicit_root: str | Path | None = None) -> Path:
    """Resolve the git repository root cleanly across invocations."""
    if explicit_root is not None:
        return Path(explicit_root).resolve()

    cwd = Path.cwd().resolve()
    res = _run_git(["rev-parse", "--show-toplevel"], cwd)
    if res.returncode == 0 and res.stdout.strip():
        return Path(res.stdout.strip()).resolve()

    # Check standard skill installation path: <repo>/.agents/skills/doc-auto-sync/scripts/
    script_path = Path(__file__).resolve()
    if len(script_path.parents) >= 5:
        candidate = script_path.parents[4]
        if (candidate / ".git").exists():
            return candidate

    return cwd


def get_git_changed_files(
    repo_root: Path, base_ref: str | None = None
) -> tuple[list[str], str]:
    """Return (normalized_changed_files, diff_source_label)."""
    if base_ref:
        res = _run_git(["diff", "--name-only", f"{base_ref}...HEAD"], repo_root)
        if res.returncode != 0:
            # Fallback to two-dot diff when merge-base is unavailable (e.g., shallow clone)
            res = _run_git(["diff", "--name-only", base_ref, "HEAD"], repo_root)
        files = [normalize_posix(line) for line in res.stdout.splitlines() if line.strip()]
        return sorted(set(files)), f"base:{base_ref}"

    # Prefer staged changes (pre-commit workflow)
    res_cached = _run_git(["diff", "--cached", "--name-only"], repo_root)
    staged = [normalize_posix(line) for line in res_cached.stdout.splitlines() if line.strip()]
    if staged:
        return sorted(set(staged)), "staged"

    # Fallback to unstaged tracked modifications + untracked files
    res_unstaged = _run_git(["diff", "--name-only"], repo_root)
    unstaged = [normalize_posix(line) for line in res_unstaged.stdout.splitlines() if line.strip()]
    res_untracked = _run_git(["ls-files", "--others", "--exclude-standard"], repo_root)
    untracked = [normalize_posix(line) for line in res_untracked.stdout.splitlines() if line.strip()]

    combined = sorted(set(unstaged + untracked))
    return combined, "working-tree"


def find_legacy_manifest(repo_root: Path) -> Path | None:
    """Locate a legacy v1 tracked_docs.json manifest if present."""
    candidates = [
        repo_root / ".agents" / "skills" / "doc-auto-sync" / "tracked_docs.json",
        repo_root / ".claude" / "skills" / "doc-auto-sync" / "tracked_docs.json",
        repo_root / "tracked_docs.json",
    ]
    for path in candidates:
        if path.exists():
            return path
    return None
