#!/usr/bin/env python3
"""
setup.py: Cross-platform personal workstation and AI development setup orchestrator.
Configures centralized AI global memory (Antigravity and/or Claude Code),
CLI utility wrappers, WezTerm visuals, and delegates runtime/app provisioning
to scripts/setup_tools.py.
"""

import argparse
import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path


def configure_terminal():
    """Ensure UTF-8 unbuffered output and ANSI color rendering on Windows consoles."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
            except Exception:
                pass
    if sys.platform == "win32":
        os.system("")


# Terminal Colors & Formatting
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


def print_header(title):
    print(f"\n{Colors.BOLD}{Colors.MAGENTA}========================================{Colors.RESET}")
    print(f"{Colors.BOLD}{Colors.MAGENTA}  {title}{Colors.RESET}")
    print(f"{Colors.BOLD}{Colors.MAGENTA}========================================{Colors.RESET}\n")


def print_step(step_num, total_steps, title):
    print(f"{Colors.BOLD}{Colors.CYAN}[{step_num}/{total_steps}]{Colors.RESET} {Colors.BOLD}{title}{Colors.RESET}")


def print_info(message):
    print(f"  {Colors.BLUE}➔{Colors.RESET} {message}")


def print_success(message):
    print(f"  {Colors.GREEN}✔{Colors.RESET} {Colors.DIM}{message}{Colors.RESET}")


def print_warn(message):
    print(f"  {Colors.YELLOW}⚠{Colors.RESET} {message}")


def print_error(message):
    print(f"  {Colors.RED}✖{Colors.RESET} {message}")


def safe_link(source: Path, target: Path) -> str:
    """
    Link target -> source using a symlink when allowed.
    On Windows without Developer Mode/Admin privileges, falls back to an NTFS
    hardlink (keeps both files synchronized without elevation) or file copy.
    """
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists() or target.is_symlink():
        target.unlink(missing_ok=True)

    try:
        target.symlink_to(source)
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


def ensure_windows_user_path(entries_to_prepend: list[Path]):
    """Prepend directories to HKCU\\Environment Path on Windows without setx truncation."""
    if sys.platform != "win32":
        return

    import ctypes
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_READ | winreg.KEY_WRITE) as key:
            try:
                current_path, reg_type = winreg.QueryValueEx(key, "Path")
            except FileNotFoundError:
                current_path, reg_type = "", winreg.REG_EXPAND_SZ

            existing = [p for p in current_path.split(";") if p.strip()]
            normalized_prepend = [str(p).rstrip("\\").lower() for p in entries_to_prepend]

            remaining = [p for p in existing if p.rstrip("\\").lower() not in normalized_prepend]
            desired = [str(p) for p in entries_to_prepend] + remaining
            new_path = ";".join(desired)

            if new_path != current_path:
                winreg.SetValueEx(key, "Path", 0, reg_type, new_path)
                # Broadcast WM_SETTINGCHANGE so new shells pick up the updated PATH
                HWND_BROADCAST = 0xFFFF
                WM_SETTINGCHANGE = 0x001A
                SMTO_ABORTIFHUNG = 0x0002
                ctypes.windll.user32.SendMessageTimeoutW(
                    HWND_BROADCAST, WM_SETTINGCHANGE, 0, "Environment", SMTO_ABORTIFHUNG, 5000, None
                )
                print_success("Updated Windows User PATH: " + ", ".join(str(p) for p in entries_to_prepend))
            else:
                print_success("Windows User PATH already configured.")
    except Exception as e:
        print_warn(f"Could not update Windows User PATH automatically: {e}")


def parse_agents_choice(choice: str) -> list[str]:
    if choice == "antigravity":
        return ["antigravity"]
    if choice == "claude":
        return ["claude"]
    return ["antigravity", "claude"]


def prompt_agent_selection(cli_agents: str | None) -> tuple[str, list[str]]:
    if cli_agents in ("antigravity", "claude", "both"):
        return cli_agents, parse_agents_choice(cli_agents)

    if not sys.stdin.isatty():
        print_info("Non-interactive terminal detected. Defaulting AI agent to 'antigravity'.")
        return "antigravity", ["antigravity"]

    print(f"{Colors.BOLD}{Colors.CYAN}Select your AI coding assistant(s):{Colors.RESET}")
    print(f"  {Colors.BOLD}1){Colors.RESET} {Colors.GREEN}Antigravity{Colors.RESET} (default - ~/.gemini/GEMINI.md + ~/AGENTS.md)")
    print(f"  {Colors.BOLD}2){Colors.RESET} {Colors.MAGENTA}Claude Code{Colors.RESET} (~/.claude/CLAUDE.md + ~/AGENTS.md + Claude CLI)")
    print(f"  {Colors.BOLD}3){Colors.RESET} {Colors.BLUE}Both{Colors.RESET} (Antigravity + Claude Code)")

    try:
        raw = input(f"\nChoose option [{Colors.BOLD}1{Colors.RESET}/2/3] (default: 1): ").strip().lower()
        if raw in ("2", "claude", "c"):
            return "claude", ["claude"]
        if raw in ("3", "both", "ambos", "b", "a"):
            return "both", ["antigravity", "claude"]
        return "antigravity", ["antigravity"]
    except (KeyboardInterrupt, EOFError):
        print("\n")
        return "antigravity", ["antigravity"]


def prompt_kunchenguid(cli_flag: bool, agents: list[str]) -> bool:
    if cli_flag:
        return True
    if "claude" not in agents:
        return False
    if not sys.stdin.isatty():
        return False

    try:
        raw = input(
            f"\nInstall optional {Colors.BOLD}Kunchenguid multi-agent toolsuite{Colors.RESET} "
            "(Firstmate, Treehouse, No-Mistakes, GNHF, Herdr)? [y/N]: "
        ).strip().lower()
        return raw in ("y", "yes", "s", "sim")
    except (KeyboardInterrupt, EOFError):
        print("\n")
        return False


def setup_cli_wrappers_windows(home_dir: Path, installed_scripts: list[tuple[Path, list[str]]]):
    bin_dir = home_dir / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)

    for dest_script, command_names in installed_scripts:
        for cmd_name in command_names:
            wrapper_path = bin_dir / f"{cmd_name}.cmd"
            wrapper_content = f'@echo off\r\npython "{dest_script}" %*\r\n'
            wrapper_path.write_text(wrapper_content, encoding="utf-8")
            print_success(f"Installed Windows CLI wrapper: {wrapper_path} -> {dest_script}")

    # Prepend mise shims and ~/bin ahead of WindowsApps stubs
    entries = []
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        entries.append(Path(local_app_data) / "mise" / "shims")
    entries.append(bin_dir)
    ensure_windows_user_path(entries)


def setup_cli_wrappers_unix(home_dir: Path, installed_scripts: list[tuple[Path, list[str]]], with_kunchenguid: bool):
    candidate_bin_dirs = [home_dir / "bin", home_dir / ".local" / "bin"]

    for dest_script, command_names in installed_scripts:
        dest_script.chmod(dest_script.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        for cmd_name in command_names:
            installed_bin = False
            for bin_dir in candidate_bin_dirs:
                try:
                    bin_dir.mkdir(parents=True, exist_ok=True)
                    bin_symlink = bin_dir / cmd_name
                    safe_link(dest_script, bin_symlink)
                    print_success(f"Installed CLI command: {bin_symlink} -> {dest_script}")
                    installed_bin = True
                    break
                except Exception:
                    pass
            if not installed_bin:
                print_warn(f"Could not create symlink for {cmd_name} in bin directories.")

    shell_configs = [
        home_dir / ".zshrc",
        home_dir / ".zprofile",
        home_dir / ".bashrc",
        home_dir / ".bash_profile",
    ]
    path_export = 'export PATH="$HOME/.local/share/mise/shims:$HOME/bin:$PATH"'
    alias_init_repo = 'alias init-repo="python3 $HOME/scripts/init_repo.py"'
    alias_git_init_repo = 'alias git-init-repo="python3 $HOME/scripts/init_repo.py"'
    alias_git_ai_commit = 'alias git-ai-commit="python3 $HOME/scripts/git_ai_commit.py"'
    alias_firstmate = 'alias firstmate="cd $HOME/.firstmate && claude"'

    for rc_file in shell_configs:
        try:
            if rc_file.exists():
                content = rc_file.read_text(encoding="utf-8")
                to_append = []
                if "$HOME/bin" not in content and "~/bin" not in content:
                    to_append.append(path_export)
                if "alias init-repo=" not in content:
                    to_append.append(alias_init_repo)
                if "alias git-init-repo=" not in content:
                    to_append.append(alias_git_init_repo)
                if "alias git-ai-commit=" not in content:
                    to_append.append(alias_git_ai_commit)
                if with_kunchenguid and "alias firstmate=" not in content:
                    to_append.append(alias_firstmate)

                if to_append:
                    with open(rc_file, "a", encoding="utf-8") as f:
                        f.write("\n# Added by Personal Setup\n" + "\n".join(to_append) + "\n")
                    print_success(f"Configured PATH and aliases in {rc_file}")
            elif rc_file.name == ".zprofile" and sys.platform == "darwin":
                lines = ["# Added by Personal Setup", path_export, alias_init_repo, alias_git_init_repo, alias_git_ai_commit]
                if with_kunchenguid:
                    lines.append(alias_firstmate)
                rc_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
                print_success(f"Created and configured {rc_file}")
        except Exception as e:
            print_warn(f"Could not update {rc_file}: {e}")


def setup_ai_memory_and_tools(args):
    configure_terminal()
    print_header("Personal System Setup")
    repo_dir = Path(__file__).parent.resolve()
    home_dir = Path.home()

    agents_arg, agents = prompt_agent_selection(args.agents)
    with_kunchenguid = prompt_kunchenguid(args.with_kunchenguid, agents)

    print_info(f"Active AI assistant(s): {Colors.BOLD}{', '.join(agents)}{Colors.RESET}")
    if with_kunchenguid:
        print_info("Kunchenguid multi-agent toolsuite: enabled")
    print()

    total_steps = 4

    # Step 1: AI Global Memory & Preferences
    print_step(1, total_steps, "Setting up AI Global Memory...")
    ai_memory_src = repo_dir / "ai_memory"
    if not ai_memory_src.exists():
        print_error(f"Source directory {ai_memory_src} does not exist.")
        sys.exit(1)

    config_ai_memory_dir = home_dir / ".config" / "ai-memory"
    config_ai_memory_dir.mkdir(parents=True, exist_ok=True)

    prefs_file = config_ai_memory_dir / "preferences.json"
    prefs_data = {
        "agents": agents,
        "agents_choice": agents_arg,
        "kunchenguid": with_kunchenguid,
    }
    prefs_file.write_text(json.dumps(prefs_data, indent=2) + "\n", encoding="utf-8")
    print_success(f"Saved agent preferences to {prefs_file}")

    claude_md_targets = [home_dir / "AGENTS.md"]
    if "antigravity" in agents:
        claude_md_targets.append(home_dir / ".gemini" / "GEMINI.md")
    if "claude" in agents:
        claude_md_targets.append(home_dir / ".claude" / "CLAUDE.md")

    files_mapping = [
        ("CLAUDE.md", "CLAUDE.md", claude_md_targets),
        ("OPINIONS.md", "OPINIONS.md", [home_dir / "OPINIONS.md"]),
        ("VOICE.md", "VOICE.md", [home_dir / "VOICE.md"]),
    ]

    for src_name, central_name, link_targets in files_mapping:
        source_file = ai_memory_src / src_name
        if not source_file.exists():
            print_warn(f"{source_file} does not exist, skipping.")
            continue

        central_file = config_ai_memory_dir / central_name
        print_info(f"Copying {src_name} -> {central_file}")
        shutil.copy2(source_file, central_file)

        for target in link_targets:
            mode = safe_link(central_file, target)
            if mode == "copy":
                print_warn(f"Copied (symlink/hardlink unavailable) {target} <- {central_file}")
            else:
                print_success(f"Linked ({mode}) {target} -> {central_file}")

    # Step 2: Scripts and CLI Tools Setup
    print()
    print_step(2, total_steps, "Setting up CLI Tools & Scripts...")
    scripts_to_install = [
        ("git_ai_commit.py", ["git-ai-commit"]),
        ("init_repo.py", ["init-repo", "git-init-repo"]),
    ]

    user_scripts_dir = home_dir / "scripts"
    user_scripts_dir.mkdir(parents=True, exist_ok=True)

    installed_scripts = []
    for script_name, command_names in scripts_to_install:
        scripts_src = repo_dir / "scripts" / script_name
        if not scripts_src.exists():
            continue
        dest_script = user_scripts_dir / script_name
        print_info(f"Copying {script_name} -> {dest_script}")
        shutil.copy2(scripts_src, dest_script)
        installed_scripts.append((dest_script, command_names))

    if sys.platform == "win32":
        setup_cli_wrappers_windows(home_dir, installed_scripts)
    else:
        setup_cli_wrappers_unix(home_dir, installed_scripts, with_kunchenguid)

    # Step 3: Application Configurations (WezTerm)
    print()
    print_step(3, total_steps, "Setting up Application Configurations (WezTerm)...")
    wezterm_src = repo_dir / "config" / "wezterm" / "wezterm.lua"
    if wezterm_src.exists():
        wezterm_dest_dir = home_dir / ".config" / "wezterm"
        wezterm_dest_dir.mkdir(parents=True, exist_ok=True)
        wezterm_dest_file = wezterm_dest_dir / "wezterm.lua"

        print_info(f"Copying wezterm.lua -> {wezterm_dest_file}")
        shutil.copy2(wezterm_src, wezterm_dest_file)

        wezterm_link = home_dir / ".wezterm.lua"
        mode = safe_link(wezterm_dest_file, wezterm_link)
        print_success(f"Linked ({mode}) {wezterm_link} -> {wezterm_dest_file}")

    # Step 4: Development Tools & Platform Apps
    print()
    print_step(4, total_steps, "Setting up Development Tools & Platform Apps...")
    if args.skip_tools:
        print_info("Skipping tools installation (--skip-tools).")
    else:
        setup_tools_script = repo_dir / "scripts" / "setup_tools.py"
        if setup_tools_script.exists():
            cmd = [sys.executable, "-u", str(setup_tools_script), "--agents", agents_arg]
            if with_kunchenguid:
                cmd.append("--with-kunchenguid")
            subprocess.run(cmd, check=False)
        else:
            print_warn(f"setup_tools.py not found at {setup_tools_script}")

    print(f"\n{Colors.BOLD}{Colors.GREEN}✔ Personal System Setup completed successfully!{Colors.RESET}\n")


def main():
    parser = argparse.ArgumentParser(description="Cross-platform personal workstation and AI development setup.")
    parser.add_argument(
        "--agents",
        choices=["antigravity", "claude", "both"],
        help="AI coding assistant(s) to configure (default: interactive prompt, or 'antigravity' when non-interactive).",
    )
    parser.add_argument(
        "--with-kunchenguid",
        action="store_true",
        help="Also install the optional Kunchenguid multi-agent toolsuite (Firstmate, Treehouse, No-Mistakes, GNHF, Herdr).",
    )
    parser.add_argument(
        "--skip-tools",
        action="store_true",
        help="Skip running scripts/setup_tools.py (only configure memory, CLI wrappers, and WezTerm).",
    )
    args = parser.parse_args()
    setup_ai_memory_and_tools(args)


if __name__ == "__main__":
    main()
