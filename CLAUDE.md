# Setup Repository - Agent Guide & Project Memory

This repository stores cross-platform computer setup scripts, CLI utilities, and global AI memory configurations for Thiago.

## Repository Architecture

- `setup.py`: Entry point script. Coordinates multi-step system setup with colorized terminal logging (`[1/N]`, `[2/N]`, `[3/N]`).
- `ai_memory/`: Source templates for global AI memory files (`CLAUDE.md`, `OPINIONS.md`, `VOICE.md`). Deployed to `~/.config/ai-memory/` and symlinked to `~/.claude/CLAUDE.md`, `~/AGENTS.md`, `~/OPINIONS.md`, `~/VOICE.md`.
- `scripts/setup_tools.py`: Modular installer for development runtimes (NVM, SDKMAN, Golang, Docker, DBeaver) and macOS apps (Maccy, Rectangle + startup login items).
- `scripts/git_ai_commit.py`: Token-optimized Git diff generator for AI commit message drafting. Installed to `~/bin/git-ai-commit`.
- `scripts/init_repo.py`: Repository initializer script. Evaluates Firstmate on machine path, links `AGENTS.md`/`CLAUDE.md`, and installs core base skills (`thiagocavalcanti/skill-doc-auto-sync`, `gh-axi`, `chrome-devtools-axi`, `skill-creator`) plus chosen AI stack (`kunchenguid` or `mattpocock`).

## Guidelines for Future Agents

1. **Everything Must Run Through the Setup Scripts (Zero Manual One-Offs)**:
   - NEVER ask the user to run manual installation, login, or configuration commands outside the setup scripts (`bootstrap.ps1`, `bootstrap.sh`, `setup.py`, `scripts/setup_tools.py`).
   - Whenever a new prerequisite, tool, authentication step (e.g., `gh auth login`), or configuration is needed on a machine, ALWAYS add it to the appropriate script first so the user only ever needs to run the setup script itself.
   - This guarantees the setup repository remains the single source of truth, stays reproducible on fresh machines, and avoids forcing the user to track ad-hoc commands.

2. **Adding New Tools / Apps**:
   - Add new software or runtime installers as modular functions inside `scripts/setup_tools.py`.
   - Maintain cross-platform compatibility checking `sys.platform` (`darwin` via Homebrew, `linux` via apt/snap/curl, `win32` via winget/mise).
   - Prefer `mise` for cross-platform language runtimes (Python, Node, Go, Java) and CLIs where supported.
   - If adding macOS GUI apps, launch them and register them in macOS Login Items using `osascript`.

3. **Terminal Logging Standards**:
   - Use `Colors` class and helper functions (`print_step`, `print_info`, `print_success`, `print_warn`, `print_error`) for clean output.

4. **Commit & Documentation Workflow**:
   - Run `python3 .agents/skills/doc-auto-sync/scripts/check_doc_sync.py` to check for stale documentation topics.
     If changes touch tracked topics, update the Markdown documentation and bump topic versions in `tracked_docs.json`.
   - Before drafting git commit messages, ALWAYS run `python3 ~/scripts/git_ai_commit.py` (or `git ai-commit`) to generate a token-optimized diff summary.

5. **New Repository Configuration**:
   - Run `init-repo` (or `git init-repo`) inside any new target directory to set up memory links, core base skills, and AI stack options.
