#!/usr/bin/env python3
"""
init_repo.py: Configures a repository by ensuring AGENTS.md (and CLAUDE.md when Claude
is enabled) are linked, installs core base skills (including doc-auto-sync),
and prompts for optional AI stack skills tailored to the user's selected agent(s).
"""

import argparse
import glob
import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path


def configure_terminal():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
            except Exception:
                pass
    if sys.platform == "win32":
        os.system("")


# Terminal Colors
class Colors:
    RESET = "\033[0m"
    BOLD = "\033[1m"
    DIM = "\033[2m"
    BLUE = "\033[34m"
    CYAN = "\033[36m"
    GREEN = "\033[32m"
    YELLOW = "\033[33m"
    RED = "\033[31m"
    MAGENTA = "\033[35m"


def print_info(msg):
    print(f"  {Colors.BLUE}➔{Colors.RESET} {msg}")


def print_success(msg):
    print(f"  {Colors.GREEN}✔{Colors.RESET} {Colors.DIM}{msg}{Colors.RESET}")


def print_warn(msg):
    print(f"  {Colors.YELLOW}⚠{Colors.RESET} {msg}")


def print_error(msg):
    print(f"  {Colors.RED}✖{Colors.RESET} {msg}")


def safe_link(source: Path, target: Path, relative_target: Path | None = None) -> str:
    """Link target -> source with Windows NTFS hardlink/copy fallback."""
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists() or target.is_symlink():
        target.unlink(missing_ok=True)

    link_arg = relative_target if relative_target is not None else source
    try:
        target.symlink_to(link_arg)
        return "symlink"
    except OSError:
        if sys.platform == "win32" and source.is_file():
            try:
                os.link(source, target)
                return "hardlink"
            except OSError:
                shutil.copy2(source, target)
                return "copy"
        raise


def load_preferred_agents(cli_agents: str | None) -> list[str]:
    if cli_agents == "antigravity":
        return ["antigravity"]
    if cli_agents == "claude":
        return ["claude"]
    if cli_agents == "both":
        return ["antigravity", "claude"]

    prefs_file = Path.home() / ".config" / "ai-memory" / "preferences.json"
    if prefs_file.exists():
        try:
            data = json.loads(prefs_file.read_text(encoding="utf-8"))
            agents = data.get("agents")
            if isinstance(agents, list) and agents:
                return [a for a in agents if a in ("antigravity", "claude")]
        except Exception:
            pass

    return ["antigravity"]


def find_mise() -> str | None:
    found = shutil.which("mise")
    if found:
        return found
    if sys.platform == "win32":
        local_app_data = os.environ.get("LOCALAPPDATA", "")
        for pattern in [
            os.path.join(local_app_data, "Microsoft", "WinGet", "Links", "mise.exe"),
            os.path.join(local_app_data, "Microsoft", "WinGet", "Packages", "jdx.mise_*", "mise", "bin", "mise.exe"),
        ]:
            matches = glob.glob(pattern)
            if matches:
                return matches[0]
    return None


def resolve_npx_prefix() -> list[str] | None:
    npx_bin = shutil.which("npx")
    if npx_bin:
        return [npx_bin]
    mise_bin = find_mise()
    if mise_bin:
        return [mise_bin, "exec", "--", "npx"]
    return None


def ensure_firstmate():
    print_info("Evaluating Firstmate configuration on machine path...")
    home = Path.home()
    firstmate_dir = home / ".firstmate"
    firstmate_bin = home / "bin" / ("firstmate.cmd" if sys.platform == "win32" else "firstmate")

    if firstmate_dir.exists() and (firstmate_bin.exists() or shutil.which("firstmate")):
        print_info("Updating Firstmate repository at ~/.firstmate...")
        res = subprocess.run(
            ["git", "-C", str(firstmate_dir), "pull"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if res.returncode == 0 or "Already up to date" in res.stdout or "Already up to date" in res.stderr:
            print_success("Firstmate is already configured on machine path at ~/.firstmate")
        else:
            print_warn(f"Firstmate update: {res.stderr.strip() or res.stdout.strip()}")
    else:
        print_info("Firstmate is not configured on machine path. Installing to ~/.firstmate...")
        res = subprocess.run(
            ["git", "clone", "https://github.com/kunchenguid/firstmate", str(firstmate_dir)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if res.returncode == 0 or firstmate_dir.exists():
            print_success("Cloned Firstmate to ~/.firstmate")
        else:
            print_error(f"Failed to clone Firstmate: {res.stderr}")

        firstmate_bin.parent.mkdir(parents=True, exist_ok=True)
        if sys.platform == "win32":
            firstmate_bin.write_text('@echo off\r\ncd /d "%USERPROFILE%\\.firstmate" && claude %*\r\n', encoding="utf-8")
        else:
            firstmate_bin.write_text('#!/bin/sh\ncd "$HOME/.firstmate" && exec claude "$@"\n', encoding="utf-8")
            firstmate_bin.chmod(firstmate_bin.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        print_success(f"Installed firstmate launcher command at {firstmate_bin}")


def prompt_stack_selection(cli_choice: str | None, agents: list[str]) -> str:
    if cli_choice in ("core", "mattpocock", "kunchenguid"):
        return cli_choice

    if not sys.stdin.isatty():
        print_info("Non-interactive terminal detected. Defaulting to 'core' skills stack.")
        return "core"

    print(f"\n{Colors.BOLD}{Colors.CYAN}Select AI Stack Option:{Colors.RESET}")
    print(f"  {Colors.BOLD}1){Colors.RESET} {Colors.GREEN}Core Base Skills only{Colors.RESET} (default - skill-creator, gh-axi, chrome-devtools-axi, doc-auto-sync)")
    print(f"  {Colors.BOLD}2){Colors.RESET} {Colors.MAGENTA}Matt Pocock AI Stack{Colors.RESET} (Core Skills + 8 mattpocock/skills)")
    if "claude" in agents:
        print(f"  {Colors.BOLD}3){Colors.RESET} {Colors.BLUE}Kunchenguid AI Stack{Colors.RESET} (Core Skills + Firstmate/Multi-Agent toolsuite)")

    try:
        prompt_opts = "[1/2/3]" if "claude" in agents else "[1/2]"
        choice = input(f"\nChoose stack {prompt_opts} (default: 1): ").strip().lower()
        if choice in ("2", "mattpocock", "m"):
            return "mattpocock"
        if choice in ("3", "kunchenguid", "k") and "claude" in agents:
            return "kunchenguid"
        return "core"
    except (KeyboardInterrupt, EOFError):
        print("\n")
        return "core"


def build_agent_flags(agents: list[str]) -> list[str]:
    flags = []
    if "antigravity" in agents:
        flags.extend(["-a", "antigravity"])
    if "claude" in agents:
        flags.extend(["-a", "claude-code"])
    return flags


def install_stack_skills(repo_dir: Path, stack_choice: str, agents: list[str]):
    npx_prefix = resolve_npx_prefix()
    if not npx_prefix:
        print_warn("npx command not found. Please install Node.js via mise to install skills.")
        return

    agent_flags = build_agent_flags(agents)
    print_info(f"Installing core base skills for {', '.join(agents)} via `npx skills@latest`...")
    base_skills = [
        ("anthropics/skills", "skill-creator", "skill-creator"),
        ("kunchenguid/gh-axi", None, "gh-axi (GitHub Extension)"),
        ("kunchenguid/chrome-devtools-axi", None, "chrome-devtools-axi (Chrome DevTools Extension)"),
        ("thiagocavalcanti/skill-doc-auto-sync", None, "doc-auto-sync (Documentation Tracker)"),
    ]
    for pkg, skill_name, label in base_skills:
        cmd = npx_prefix + ["-y", "skills@latest", "add", pkg] + agent_flags + ["-y"]
        if skill_name:
            cmd.extend(["--skill", skill_name])
        try:
            res = subprocess.run(
                cmd,
                cwd=str(repo_dir),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            if res.returncode == 0:
                print_success(f"Installed '{label}' via `npx skills@latest`")
            else:
                print_warn(f"`npx skills` error installing {label}: {res.stderr.strip() or res.stdout.strip()}")
        except Exception as e:
            print_warn(f"Failed to install {label}: {e}")

    if stack_choice == "kunchenguid":
        print_success("Kunchenguid Multi-Agent AI Toolsuite configured.")
    elif stack_choice == "mattpocock":
        print_info("Installing Matt Pocock AI Stack skills via `npx skills@latest add mattpocock/skills`...")
        matt_skills = [
            "setup-matt-pocock-skills",
            "ask-matt",
            "grill-with-docs",
            "wayfinder",
            "to-spec",
            "to-tickets",
            "implement",
            "code-review",
        ]
        cmd = npx_prefix + ["-y", "skills@latest", "add", "mattpocock/skills"] + agent_flags + ["-y"]
        for sk in matt_skills:
            cmd.extend(["--skill", sk])
        try:
            res = subprocess.run(
                cmd,
                cwd=str(repo_dir),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            if res.returncode == 0:
                print_success(f"Installed Matt Pocock skills ({', '.join(matt_skills)})")
            else:
                print_warn(f"Error installing Matt Pocock skills: {res.stderr.strip() or res.stdout.strip()}")
        except Exception as e:
            print_warn(f"Failed to install Matt Pocock skills: {e}")


def init_repository(target_path: str, cli_stack: str | None = None, cli_agents: str | None = None):
    configure_terminal()
    repo_dir = Path(target_path).resolve()
    agents = load_preferred_agents(cli_agents)

    print(f"\n{Colors.BOLD}{Colors.CYAN}Initializing repository at:{Colors.RESET} {repo_dir}")
    print_info(f"Target AI agent(s): {Colors.BOLD}{', '.join(agents)}{Colors.RESET}\n")

    if not repo_dir.exists():
        repo_dir.mkdir(parents=True, exist_ok=True)
        print_info(f"Created repository directory: {repo_dir}")

    # 1. Handle Repository Memory Files
    agents_md = repo_dir / "AGENTS.md"
    claude_md = repo_dir / "CLAUDE.md"
    has_agents = agents_md.exists() or agents_md.is_symlink()
    has_claude = claude_md.exists() or claude_md.is_symlink()

    if "claude" in agents:
        if has_agents and not has_claude:
            print_info("Found existing AGENTS.md.")
            mode = safe_link(agents_md, claude_md, relative_target=Path("AGENTS.md"))
            print_success(f"Linked ({mode}): CLAUDE.md -> AGENTS.md")
        elif has_claude and not has_agents:
            print_info("Found existing CLAUDE.md.")
            mode = safe_link(claude_md, agents_md, relative_target=Path("CLAUDE.md"))
            print_success(f"Linked ({mode}): AGENTS.md -> CLAUDE.md")
        elif not has_agents and not has_claude:
            print_info("No AGENTS.md or CLAUDE.md found.")
            agents_md.write_text("", encoding="utf-8")
            print_success("Created base AGENTS.md file.")
            mode = safe_link(agents_md, claude_md, relative_target=Path("AGENTS.md"))
            print_success(f"Linked ({mode}): CLAUDE.md -> AGENTS.md")
        else:
            print_info("Both AGENTS.md and CLAUDE.md already exist.")
    else:
        # Antigravity reads AGENTS.md natively
        if has_claude and not has_agents:
            print_info("Found existing CLAUDE.md.")
            mode = safe_link(claude_md, agents_md, relative_target=Path("CLAUDE.md"))
            print_success(f"Linked ({mode}): AGENTS.md -> CLAUDE.md")
        elif not has_agents:
            agents_md.write_text("", encoding="utf-8")
            print_success("Created base AGENTS.md file.")
        else:
            print_info("AGENTS.md already exists.")

    # 2. Stack Prompt & Skills Installation
    chosen_stack = prompt_stack_selection(cli_stack, agents)
    print_info(f"Selected stack: {Colors.BOLD}{chosen_stack}{Colors.RESET}")

    if chosen_stack == "kunchenguid" and "claude" in agents:
        ensure_firstmate()

    install_stack_skills(repo_dir, chosen_stack, agents)

    print(f"\n{Colors.BOLD}{Colors.GREEN}✔ Repository successfully configured!{Colors.RESET}\n")


def main():
    parser = argparse.ArgumentParser(
        description="Configure a repository with AGENTS.md/CLAUDE.md links, core skills (including doc-auto-sync), and optional AI stack skills."
    )
    parser.add_argument("path", nargs="?", default=".", help="Target repository directory path (default: current directory)")
    parser.add_argument("--stack", choices=["core", "mattpocock", "kunchenguid"], help="AI Stack to install")
    parser.add_argument(
        "--agents",
        choices=["antigravity", "claude", "both"],
        help="Override target AI agent(s) saved by setup.py",
    )
    args = parser.parse_args()

    init_repository(args.path, cli_stack=args.stack, cli_agents=args.agents)


if __name__ == "__main__":
    main()
