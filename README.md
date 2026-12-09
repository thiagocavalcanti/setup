---
type: Guide
title: 🚀 Personal Workstation & AI Development Setup
description: AI memory templates, Antigravity/Claude agent selection, and global symlinks/hardlinks
status: stable
generated:
  by: agent:antigravity/doc-auto-sync
  at: 2026-12-09T01:12:40Z
x-doc-sync-patterns:
  - setup.py
  - ai_memory/*
  - scripts/init_repo.py
  - scripts/git_ai_commit.py
  - scripts/setup_tools.py
  - config/wezterm/wezterm.lua
  - bootstrap.ps1
  - bootstrap.sh
x-doc-sync-migrated-from:
  format: doc-auto-sync-v1
  manifest_version: 1.0.0
  topics_merged: 5
  max_topic_version: 3
---

# 🚀 Personal Workstation & AI Development Setup

<p align="center">
  <img src="https://img.shields.io/badge/platform-macOS%20%7C%20Linux%20%7C%20Windows-blue?style=for-the-badge" alt="Platform Support" />
  <img src="https://img.shields.io/badge/runtimes-mise-brightgreen?style=for-the-badge" alt="mise Runtime Manager" />
  <img src="https://img.shields.io/badge/license-MIT-purple?style=for-the-badge" alt="MIT License" />
</p>

An automated, cross-platform workstation provisioner designed for modern software development and AI-assisted coding workflows.

Running a single bootstrap command (`.\bootstrap.ps1` on Windows or `./bootstrap.sh` on macOS/Linux) installs Git and `mise`, provisions Python via `mise`, configures central AI memory for Antigravity and/or Claude Code, sets up CLI utilities, configures WezTerm, and installs core developer runtimes and apps.

---

## 🌟 Highlights & Features

### 🧠 1. Centralized AI Global Memory & Agent Selection
- **Interactive Agent Selection**: Prompts on setup (or accepts `--agents antigravity|claude|both`) to choose between **Antigravity** (default), **Claude Code**, or **Both**, saving your preference to `~/.config/ai-memory/preferences.json`.
- **Centralized Guidelines**: Stores master memory files (`CLAUDE.md`, `OPINIONS.md`, `VOICE.md`) at `~/.config/ai-memory/`.
- **Cross-Platform Linking**: Links `~/.gemini/GEMINI.md` (Antigravity) and/or `~/.claude/CLAUDE.md` (Claude Code) along with `~/AGENTS.md`, `~/OPINIONS.md`, and `~/VOICE.md`.
  Uses symlinks on Unix and falls back to NTFS hardlinks on Windows without requiring Administrator privileges or Developer Mode.

### ⚡ 2. Repository Initializer & CLI Utilities
- **`init-repo` / `git-init-repo`**:
  - Reads your saved agent preference from `~/.config/ai-memory/preferences.json` (overridable via `--agents`).
  - Ensures `AGENTS.md` is present and links `CLAUDE.md` when Claude Code is enabled.
  - Installs **Core Base Skills** into every repository via `npx skills@latest` scoped to your selected agent(s):
    - `skill-creator` (`anthropics/skills`)
    - `gh-axi` (`kunchenguid/gh-axi`)
    - `chrome-devtools-axi` (`kunchenguid/chrome-devtools-axi`)
    - `doc-auto-sync` (`thiagocavalcanti/skill-doc-auto-sync`)
  - Interactively prompts (or accepts `--stack core|mattpocock|kunchenguid`) for optional AI skill stacks:
    - 🟢 **Core Base Skills** (default): Installs only the 4 core base skills.
    - 🟣 **Matt Pocock AI Stack**: Core Base Skills + 8 `mattpocock/skills` (`setup-matt-pocock-skills`, `ask-matt`, `grill-with-docs`, `wayfinder`, `to-spec`, `to-tickets`, `implement`, `code-review`).
    - 🔵 **Kunchenguid AI Stack** *(optional, Claude)*: Core Base Skills + Firstmate/Multi-Agent toolsuite.
- **`git-ai-commit`**:
  - Token-optimized Git diff generator that caps diff patches at 150 lines and filters lockfiles/binaries for concise, low-cost AI commit message generation.
- **Cross-Platform Wrappers**: Installs executable symlinks in `~/bin` on macOS/Linux and `.cmd` wrappers in `%USERPROFILE%\bin` (added to User `PATH` ahead of WindowsApps stubs) on Windows.

### 🛠️ 3. Developer Runtimes & Applications
- **Git & GitHub CLI (`gh`)**: Installs `Git` (with interactive global `user.name`/`user.email` setup) and `gh` (with interactive `gh auth login` and `gh auth setup-git`).
- **Unified Runtime Manager (`mise`)**: Replaces NVM and SDKMAN! with a single cross-platform tool managing global versions of:
  - **Python** (`python@latest`)
  - **Node.js** (`node@lts`)
  - **Go** (`go@latest`)
  - **Java** (`java@lts`)
- **Core Dev Apps**: **Docker** (with automated **WSL 2** provisioning via `wsl --install --no-distribution` on Windows before Docker Desktop), **DBeaver Community**, **WezTerm**, and **Hack Nerd Font** (auto-installed on macOS, Linux, and Windows user scope).
- **Windows Productivity Apps**: **Microsoft PowerToys** (installed via `winget`).
- **macOS Productivity Apps**: **Maccy**, **Rectangle**, and **OpenSuperWhisper** (configured with auto-detection for English and Brazilian Portuguese) installed via Homebrew Cask and registered in macOS Login Items.
- **Claude Code CLI** *(when Claude is selected)*: Installs `@anthropic-ai/claude-code` via `npm`.
- **Optional Multi-Agent Suite (`--with-kunchenguid`)**: Optionally installs [Firstmate](https://github.com/kunchenguid/firstmate), [Treehouse](https://github.com/kunchenguid/treehouse), [No-Mistakes](https://github.com/kunchenguid/no-mistakes), [GNHF](https://github.com/kunchenguid/gnhf), and [Herdr](https://github.com/ogulcancelik/herdr).

### 🎨 4. WezTerm Terminal Visuals
- Deploys custom [`config/wezterm/wezterm.lua`](config/wezterm/wezterm.lua) to `~/.config/wezterm/wezterm.lua` (linked to `~/.wezterm.lua`).
- **Theme**: `rose-pine-moon`
- **Font**: `Hack Nerd Font` (size `15.0`) with cross-platform fallbacks (`Cascadia Mono`, `Consolas`, `Menlo`, `Monaco`, `Courier New`).
- **Effects**: `opacity = 0.8`, macOS background blur (`50`), Windows `Acrylic` backdrop with `INTEGRATED_BUTTONS|RESIZE`, and dynamic focus dimming on unfocused windows.

---

## 🚀 Quick Start

### Windows (PowerShell)

Run in an interactive PowerShell window (or as Administrator for unattended UAC installs):

```powershell
powershell -ExecutionPolicy Bypass -File .\bootstrap.ps1

# Or pass flags directly:
powershell -ExecutionPolicy Bypass -File .\bootstrap.ps1 --agents antigravity
powershell -ExecutionPolicy Bypass -File .\bootstrap.ps1 --agents both --with-kunchenguid
```

### macOS & Linux

```bash
git clone https://github.com/thiagocavalcanti/setup.git
cd setup
./bootstrap.sh
```

### Initializing a New Project Repository

Run `init-repo` inside any project folder:

```bash
init-repo /path/to/my-new-repo

# Or pass stack and agent overrides via CLI:
init-repo /path/to/my-new-repo --stack mattpocock --agents antigravity
```

---

## 📁 Repository Architecture

```text
setup/
├── bootstrap.ps1               # Windows bootstrap (Git + mise + Python -> setup.py)
├── bootstrap.sh                # macOS/Linux bootstrap (Git + mise + Python -> setup.py)
├── setup.py                    # Main setup orchestrator (4-step workflow + agent prompt)
├── CLAUDE.md                   # Repository guide & premises for AI coding assistants
├── README.md                   # Project documentation
├── ai_memory/                  # Master AI memory templates
│   ├── CLAUDE.md
│   ├── OPINIONS.md
│   └── VOICE.md
├── config/
│   └── wezterm/
│       └── wezterm.lua         # Cross-platform WezTerm configuration script
└── scripts/
    ├── setup_tools.py          # Modular tools, mise runtimes, auth, & platform apps installer
    ├── init_repo.py            # Repository initializer (memory links + skill stacks)
    └── git_ai_commit.py        # Token-optimized diff summarizer
```

---

## 📜 License

This repository is open source and available under the [MIT License](LICENSE).
