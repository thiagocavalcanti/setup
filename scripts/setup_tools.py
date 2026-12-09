#!/usr/bin/env python3
"""
setup_tools.py: Cross-platform installer for core developer tools (Git, GitHub CLI,
mise with Python/Node LTS/Go/Java LTS, WSL 2 on Windows, Docker, DBeaver, WezTerm,
Hack Nerd Font), Windows apps (PowerToys), macOS apps (Maccy, Rectangle,
OpenSuperWhisper), and optional AI CLIs / Kunchenguid multi-agent toolsuite.
"""

import argparse
import glob
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path


PENDING_ADMIN_INSTALLS: list[tuple[str, str]] = []
PENDING_ADMIN_TASKS: list[tuple[str, str]] = []
REBOOT_REQUIRED_REASONS: list[str] = []


def configure_terminal():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
            except Exception:
                pass
    if sys.platform == "win32":
        os.system("")


def is_windows_admin() -> bool:
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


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


def print_info(msg):
    print(f"  {Colors.BLUE}➔{Colors.RESET} {msg}")


def print_success(msg):
    print(f"  {Colors.GREEN}✔{Colors.RESET} {Colors.DIM}{msg}{Colors.RESET}")


def print_warn(msg):
    print(f"  {Colors.YELLOW}⚠{Colors.RESET} {msg}")


def print_error(msg):
    print(f"  {Colors.RED}✖{Colors.RESET} {msg}")


def run_cmd(cmd, shell=False, check=False, env=None, timeout=180):
    try:
        res = subprocess.run(
            cmd,
            shell=shell,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=check,
            env=env,
            timeout=timeout,
        )
        return res.returncode == 0, (res.stdout or "").strip(), (res.stderr or "").strip(), res.returncode
    except subprocess.TimeoutExpired:
        return False, "", f"Command timed out after {timeout}s (may be waiting on a UAC/interactive prompt).", -2
    except Exception as e:
        return False, "", str(e), -1


def refresh_windows_path():
    """Reload Machine + User PATH from the Windows Registry into os.environ['PATH']."""
    if sys.platform != "win32":
        return

    import winreg

    parts = []
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        shims_dir = Path(local_app_data) / "mise" / "shims"
        if shims_dir.exists():
            parts.append(str(shims_dir))

    user_bin = Path.home() / "bin"
    if user_bin.exists():
        parts.append(str(user_bin))

    reg_sources = [
        (winreg.HKEY_CURRENT_USER, "Environment"),
        (winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
    ]
    for root, subkey in reg_sources:
        try:
            with winreg.OpenKey(root, subkey, 0, winreg.KEY_READ) as key:
                val, _ = winreg.QueryValueEx(key, "Path")
                parts.extend([p for p in val.split(";") if p.strip()])
        except OSError:
            pass

    seen = set()
    merged = []
    for p in parts:
        norm = p.rstrip("\\").lower()
        if norm and norm not in seen:
            seen.add(norm)
            merged.append(p)
    os.environ["PATH"] = ";".join(merged)


def winget_install(pkg_id: str, display_name: str, requires_admin: bool = False, scope: str | None = None) -> bool:
    """Install a package via winget with non-interactive flags and explicit status checking."""
    winget_bin = shutil.which("winget")
    if not winget_bin:
        print_error(f"winget not found. Cannot auto-install {display_name} ({pkg_id}).")
        return False

    if requires_admin and not is_windows_admin() and not sys.stdin.isatty():
        print_warn(
            f"Skipping {display_name} ({pkg_id}) in non-interactive non-elevated session "
            "(installer requires Administrator/UAC)."
        )
        PENDING_ADMIN_INSTALLS.append((pkg_id, display_name))
        return False

    print_info(f"Installing {display_name} via winget ({pkg_id})...")
    cmd = [
        winget_bin,
        "install",
        "--id",
        pkg_id,
        "-e",
        "--source",
        "winget",
        "--silent",
        "--accept-package-agreements",
        "--accept-source-agreements",
    ]
    if scope:
        cmd.extend(["--scope", scope])

    ok, out, err, code = run_cmd(cmd, timeout=180)
    combined = f"{out}\n{err}".lower()

    # Winget returns -1978335189 (0x8A15002B) when the package is already installed with no upgrade
    already_installed = (
        code == -1978335189
        or "already installed" in combined
        or "já está instalado" in combined
        or "no available upgrade found" in combined
        or "nenhuma atualização disponível" in combined
    )
    if ok or already_installed:
        refresh_windows_path()
        print_success(f"{display_name} installed/verified via winget.")
        return True

    print_warn(
        f"Could not install {display_name} via winget (exit code {code}). "
        f"Run in an Administrator terminal: winget install --id {pkg_id} -e"
    )
    if err or out:
        last_line = (err or out).splitlines()[-1]
        print_warn(f"  winget detail: {last_line}")
    PENDING_ADMIN_INSTALLS.append((pkg_id, display_name))
    return False


def get_brew_bin() -> str | None:
    brew_bin = shutil.which("brew") or "/opt/homebrew/bin/brew"
    return brew_bin if os.path.exists(brew_bin) else None


def find_mise() -> str | None:
    if sys.platform == "win32":
        refresh_windows_path()
    found = shutil.which("mise")
    if found:
        return found

    candidates = []
    if sys.platform == "win32":
        local_app_data = os.environ.get("LOCALAPPDATA", "")
        if local_app_data:
            candidates.extend([
                os.path.join(local_app_data, "Microsoft", "WinGet", "Links", "mise.exe"),
                os.path.join(local_app_data, "mise", "bin", "mise.exe"),
            ])
            candidates.extend(
                glob.glob(os.path.join(local_app_data, "Microsoft", "WinGet", "Packages", "jdx.mise_*", "mise", "bin", "mise.exe"))
            )
    else:
        candidates.extend([
            str(Path.home() / ".local" / "bin" / "mise"),
            "/opt/homebrew/bin/mise",
            "/usr/local/bin/mise",
        ])

    for candidate in candidates:
        if os.path.exists(candidate):
            return candidate
    return None


def configure_git_identity():
    git_bin = shutil.which("git") or (r"C:\Program Files\Git\cmd\git.exe" if sys.platform == "win32" else None)
    if not git_bin or not os.path.exists(git_bin):
        return

    _, name, _, _ = run_cmd([git_bin, "config", "--global", "user.name"])
    _, email, _, _ = run_cmd([git_bin, "config", "--global", "user.email"])
    if name and email:
        print_success(f"Git global identity already configured ({name} <{email}>).")
        return

    if not sys.stdin.isatty():
        print_warn("Git global user.name/user.email not set. Run `git config --global user.name/user.email` in an interactive terminal.")
        return

    print_info("Configuring Git global identity...")
    try:
        if not name:
            entered_name = input("  Git user.name [Thiago Cavalcanti]: ").strip() or "Thiago Cavalcanti"
            run_cmd([git_bin, "config", "--global", "user.name", entered_name])
            print_success(f"Set global git user.name = {entered_name}")
        if not email:
            entered_email = input("  Git user.email [thiago.ccoliveira@gmail.com]: ").strip() or "thiago.ccoliveira@gmail.com"
            run_cmd([git_bin, "config", "--global", "user.email", entered_email])
            print_success(f"Set global git user.email = {entered_email}")
    except (KeyboardInterrupt, EOFError):
        print("\n")
        print_warn("Skipped Git identity configuration.")


def install_git():
    print_info("Checking Git...")
    has_git = shutil.which("git") is not None or (
        sys.platform == "win32" and os.path.exists(r"C:\Program Files\Git\cmd\git.exe")
    )
    if has_git:
        git_bin = shutil.which("git") or r"C:\Program Files\Git\cmd\git.exe"
        ok, out, _, _ = run_cmd([git_bin, "--version"])
        print_success(f"Git is already installed ({out if ok else git_bin}).")
        configure_git_identity()
        return

    if sys.platform == "win32":
        winget_install("Git.Git", "Git", requires_admin=True)
    elif sys.platform == "darwin":
        brew_bin = get_brew_bin()
        if brew_bin:
            ok, _, err, _ = run_cmd([brew_bin, "install", "git"])
            print_success("Git installed via Homebrew.") if ok else print_error(f"Failed to install Git: {err}")
    elif sys.platform == "linux":
        run_cmd("sudo apt-get update && sudo apt-get install -y git", shell=True)

    configure_git_identity()


def install_mise_and_runtimes() -> str | None:
    print_info("Checking mise (unified runtime manager for Python, Node, Go, Java)...")
    mise_bin = find_mise()

    if not mise_bin:
        if sys.platform == "win32":
            if winget_install("jdx.mise", "mise"):
                mise_bin = find_mise()
        elif sys.platform == "darwin":
            brew_bin = get_brew_bin()
            if brew_bin:
                print_info("Installing mise via Homebrew...")
                ok, _, err, _ = run_cmd([brew_bin, "install", "mise"])
                if ok:
                    mise_bin = find_mise()
                else:
                    print_error(f"Failed to install mise via Homebrew: {err}")
        elif sys.platform == "linux":
            print_info("Installing mise via official script...")
            run_cmd("curl -fsSL https://mise.run | sh", shell=True)
            mise_bin = find_mise()

    if not mise_bin:
        print_error("mise is not available. Skipping Python, Node, Go, and Java provisioning.")
        return None

    ok, ver, _, _ = run_cmd([mise_bin, "--version"])
    print_success(f"mise is ready ({ver if ok else mise_bin}).")

    # Install latest Python, Node LTS, Go latest, and Java LTS globally via mise
    runtimes = [
        ("python@latest", "Python (latest)"),
        ("node@lts", "Node.js (LTS)"),
        ("go@latest", "Go (latest)"),
        ("java@lts", "Java (LTS)"),
    ]
    for spec, label in runtimes:
        print_info(f"Ensuring {label} via `mise use -g {spec}`...")
        ok, out, err, _ = run_cmd([mise_bin, "use", "-g", spec])
        if ok:
            print_success(f"{label} configured globally via mise.")
        else:
            # Fallback for Java if 'java@lts' alias is unavailable in a specific mise version
            if spec == "java@lts":
                print_info("Retrying Java LTS with `mise use -g java@temurin-21`...")
                ok2, _, err2, _ = run_cmd([mise_bin, "use", "-g", "java@temurin-21"])
                if ok2:
                    print_success("Java (Temurin 21 LTS) configured globally via mise.")
                    continue
                err = err2 or err
            print_warn(f"Could not configure {label} via mise: {err or out}")

    run_cmd([mise_bin, "reshim"])
    if sys.platform == "win32":
        refresh_windows_path()
    else:
        shims = str(Path.home() / ".local" / "share" / "mise" / "shims")
        if shims not in os.environ.get("PATH", ""):
            os.environ["PATH"] = f"{shims}:{os.environ.get('PATH', '')}"

    # Verify installed runtime versions
    for tool_name, version_args in [
        ("python", ["python", "--version"]),
        ("node", ["node", "--version"]),
        ("go", ["go", "version"]),
        ("java", ["java", "-version"]),
    ]:
        ok, out, err, _ = run_cmd([mise_bin, "exec", "--"] + version_args)
        ver_line = (out or err).splitlines()[0] if (out or err) else ""
        if ok and ver_line:
            print_success(f"Verified {tool_name}: {ver_line}")

    return mise_bin


def ensure_gh_auth():
    gh_bin = shutil.which("gh") or (r"C:\Program Files\GitHub CLI\gh.exe" if sys.platform == "win32" else None)
    if not gh_bin or not os.path.exists(gh_bin):
        return

    ok, _, _, _ = run_cmd([gh_bin, "auth", "status"])
    if ok:
        print_success("GitHub CLI (gh) is already authenticated.")
        return

    if not sys.stdin.isatty():
        print_warn("GitHub CLI (gh) is not authenticated. Run `gh auth login` in an interactive terminal.")
        return

    print_info("GitHub CLI (gh) is not authenticated. Starting interactive login...")
    try:
        res = subprocess.run([gh_bin, "auth", "login", "--hostname", "github.com", "--git-protocol", "https", "--web"])
        if res.returncode == 0:
            run_cmd([gh_bin, "auth", "setup-git"])
            print_success("GitHub CLI authenticated and Git HTTPS credentials configured.")
        else:
            print_warn("GitHub CLI login was not completed. You can run `gh auth login` later.")
    except (KeyboardInterrupt, EOFError):
        print("\n")
        print_warn("Skipped GitHub CLI login.")


def install_gh(mise_bin: str | None = None):
    print_info("Checking GitHub CLI (gh)...")
    has_gh = shutil.which("gh") is not None or (
        sys.platform == "win32" and os.path.exists(r"C:\Program Files\GitHub CLI\gh.exe")
    )
    if has_gh:
        gh_bin = shutil.which("gh") or r"C:\Program Files\GitHub CLI\gh.exe"
        ok, out, _, _ = run_cmd([gh_bin, "--version"])
        first_line = out.splitlines()[0] if ok and out else gh_bin
        print_success(f"GitHub CLI is already installed ({first_line}).")
        ensure_gh_auth()
        return

    if mise_bin:
        print_info("Installing GitHub CLI (gh) globally via mise (no UAC required)...")
        ok, out, err, _ = run_cmd([mise_bin, "use", "-g", "gh@latest"])
        if ok:
            run_cmd([mise_bin, "reshim"])
            if sys.platform == "win32":
                refresh_windows_path()
            print_success("GitHub CLI (gh) installed globally via mise.")
            ensure_gh_auth()
            return
        print_warn(f"Could not install gh via mise: {err or out}")

    if sys.platform == "win32":
        winget_install("GitHub.cli", "GitHub CLI (gh)", requires_admin=True)
    elif sys.platform == "darwin":
        brew_bin = get_brew_bin()
        if brew_bin:
            ok, _, err, _ = run_cmd([brew_bin, "install", "gh"])
            print_success("GitHub CLI installed via Homebrew.") if ok else print_error(f"Failed to install gh: {err}")

    ensure_gh_auth()


def _decode_windows_output(data: bytes) -> str:
    """Decode output from Windows tools such as wsl.exe that emit UTF-16LE by default."""
    if not data:
        return ""
    if b"\x00" in data:
        return data.decode("utf-16-le", errors="replace").lstrip("\ufeff").strip()
    return data.decode("utf-8", errors="replace").lstrip("\ufeff").strip()


def run_wsl_cmd(args: list[str], timeout: int = 180):
    """Run wsl.exe capturing raw bytes so UTF-16LE output decodes cleanly."""
    try:
        res = subprocess.run(args, capture_output=True, check=False, timeout=timeout)
        return (
            res.returncode == 0,
            _decode_windows_output(res.stdout),
            _decode_windows_output(res.stderr),
            res.returncode,
        )
    except subprocess.TimeoutExpired:
        return False, "", f"Command timed out after {timeout}s (may be waiting on a UAC/interactive prompt).", -2
    except Exception as e:
        return False, "", str(e), -1


def find_wsl() -> str | None:
    if sys.platform != "win32":
        return None
    found = shutil.which("wsl")
    if found:
        return found
    system_wsl = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "System32", "wsl.exe")
    return system_wsl if os.path.exists(system_wsl) else None


def install_wsl() -> bool:
    """Ensure WSL 2 is installed on Windows (required by Docker Desktop's WSL 2 backend)."""
    if sys.platform != "win32":
        return True

    print_info("Checking WSL 2 (required for Docker Desktop backend)...")
    wsl_bin = find_wsl()
    if not wsl_bin:
        print_warn("wsl.exe not found on this Windows installation. Docker Desktop WSL 2 backend requires WSL 2.")
        return False

    ver_ok, ver_out, _, _ = run_wsl_cmd([wsl_bin, "--version"], timeout=30)
    status_ok, status_out, status_err, _ = run_wsl_cmd([wsl_bin, "--status"], timeout=30)

    if ver_ok and status_ok:
        run_wsl_cmd([wsl_bin, "--set-default-version", "2"], timeout=30)
        first_line = ver_out.splitlines()[0] if ver_out else "WSL 2"
        print_success(f"WSL 2 is already installed and ready ({first_line}).")
        return True

    if ver_ok and not status_ok:
        detail = (status_err or status_out).splitlines()[0] if (status_err or status_out) else "status check failed"
        print_warn(f"WSL 2 package is installed, but WSL is not active yet ({detail}).")
        REBOOT_REQUIRED_REASONS.append("WSL 2 / Virtual Machine Platform activation (required before starting Docker Desktop)")
        return False

    if not is_windows_admin() and not sys.stdin.isatty():
        print_warn(
            "Skipping WSL 2 installation in non-interactive non-elevated session "
            "(requires Administrator/UAC)."
        )
        PENDING_ADMIN_TASKS.append(("WSL 2 (Docker Desktop backend)", "wsl --install --no-distribution"))
        return False

    def _run_wsl_install(extra_args: list[str] | None = None):
        install_args = ["--install", "--no-distribution"] + (extra_args or [])
        if is_windows_admin():
            return run_wsl_cmd([wsl_bin] + install_args, timeout=600)
        arg_list = ",".join(f"'{a}'" for a in install_args)
        escaped_bin = wsl_bin.replace("'", "''")
        ps_cmd = (
            f"$p = Start-Process -FilePath '{escaped_bin}' "
            f"-ArgumentList {arg_list} -Verb RunAs -Wait -PassThru; "
            "if ($null -eq $p) { exit 1 }; exit $p.ExitCode"
        )
        return run_cmd(["powershell", "-NoProfile", "-Command", ps_cmd], timeout=600)

    print_info("Installing WSL 2 via `wsl --install --no-distribution` (may prompt for UAC)...")
    ok, out, err, code = _run_wsl_install()
    combined = f"{out}\n{err}".lower()
    user_canceled = (
        code == 1223
        or "canceled by the user" in combined
        or "cancelled by the user" in combined
        or "cancelada pelo usu" in combined
    )

    # Fallback to --web-download if Microsoft Store acquisition failed and user did not cancel UAC
    if code not in (0, 3010) and not user_canceled:
        print_info("Retrying WSL 2 installation with `--web-download`...")
        ok, out, err, code = _run_wsl_install(["--web-download"])

    if code in (0, 3010):
        _, _, _, post_status_code = run_wsl_cmd([wsl_bin, "--status"], timeout=30)
        if code == 3010 or post_status_code != 0:
            print_success("WSL 2 installed. A Windows restart is required to finish activating Virtual Machine Platform.")
            REBOOT_REQUIRED_REASONS.append("WSL 2 / Virtual Machine Platform activation (required before starting Docker Desktop)")
        else:
            run_wsl_cmd([wsl_bin, "--set-default-version", "2"], timeout=30)
            print_success("WSL 2 installed and ready.")
        return True

    print_warn(f"Could not install WSL 2 automatically (exit code {code}).")
    if err or out:
        last_line = (err or out).splitlines()[-1]
        print_warn(f"  wsl detail: {last_line}")
    PENDING_ADMIN_TASKS.append(("WSL 2 (Docker Desktop backend)", "wsl --install --no-distribution"))
    return False


def install_docker():
    print_info("Checking Docker...")
    has_docker = (
        shutil.which("docker") is not None
        or os.path.exists("/Applications/Docker.app")
        or (sys.platform == "win32" and os.path.exists(r"C:\Program Files\Docker\Docker\Docker Desktop.exe"))
    )
    if has_docker:
        print_success("Docker is already installed.")
        return

    if sys.platform == "darwin":
        brew_bin = get_brew_bin()
        if brew_bin:
            print_info("Installing Docker via Homebrew Cask...")
            ok, _, err, _ = run_cmd([brew_bin, "install", "--cask", "docker"])
            print_success("Docker installed successfully.") if ok else print_error(f"Failed to install Docker: {err}")
    elif sys.platform == "linux":
        print_info("Installing Docker via official script...")
        run_cmd("curl -fsSL https://get.docker.com | sh", shell=True)
    elif sys.platform == "win32":
        if winget_install("Docker.DockerDesktop", "Docker Desktop", requires_admin=True):
            REBOOT_REQUIRED_REASONS.append("Docker Desktop (sign out/restart Windows so `docker-users` group membership takes effect)")


def install_dbeaver():
    print_info("Checking DBeaver...")
    local_app_data = os.environ.get("LOCALAPPDATA", "")
    has_dbeaver = (
        shutil.which("dbeaver") is not None
        or os.path.exists("/Applications/DBeaver.app")
        or (
            sys.platform == "win32"
            and (
                os.path.exists(r"C:\Program Files\DBeaver\dbeaver.exe")
                or os.path.exists(os.path.join(local_app_data, "DBeaver", "dbeaver.exe"))
            )
        )
    )
    if has_dbeaver:
        print_success("DBeaver is already installed.")
        return

    if sys.platform == "darwin":
        brew_bin = get_brew_bin()
        if brew_bin:
            print_info("Installing DBeaver via Homebrew Cask...")
            ok, _, err, _ = run_cmd([brew_bin, "install", "--cask", "dbeaver-community"])
            print_success("DBeaver installed successfully.") if ok else print_error(f"Failed to install DBeaver: {err}")
    elif sys.platform == "linux":
        run_cmd("sudo snap install dbeaver-ce", shell=True)
    elif sys.platform == "win32":
        winget_install("DBeaver.DBeaver.Community", "DBeaver Community", scope="user")


def install_wezterm():
    print_info("Checking WezTerm...")
    has_wezterm = (
        shutil.which("wezterm") is not None
        or os.path.exists("/Applications/WezTerm.app")
        or (sys.platform == "win32" and os.path.exists(r"C:\Program Files\WezTerm\wezterm-gui.exe"))
    )
    if has_wezterm:
        print_success("WezTerm is already installed.")
        return

    if sys.platform == "darwin":
        brew_bin = get_brew_bin()
        if brew_bin:
            print_info("Installing WezTerm via Homebrew Cask...")
            ok, out, err, _ = run_cmd([brew_bin, "install", "--cask", "wezterm"])
            if ok or os.path.exists("/Applications/WezTerm.app"):
                print_success("WezTerm installed successfully.")
            else:
                print_error(f"Failed to install WezTerm: {err or out}")
        else:
            print_error("Homebrew is required to install WezTerm on macOS.")
    elif sys.platform == "linux":
        print_info("Installing WezTerm via package manager...")
        run_cmd(
            "curl -fsSL https://apt.fury.io/wez/gpg.key | sudo gpg --yes --dearmor -o /etc/apt/trusted.gpg.d/wezterm-fury.gpg "
            "&& echo 'deb https://apt.fury.io/wez/ * *' | sudo tee /etc/apt/sources.list.d/wezterm.list "
            "&& sudo apt-get update && sudo apt-get install -y wezterm",
            shell=True,
        )
    elif sys.platform == "win32":
        winget_install("wez.wezterm", "WezTerm", requires_admin=True)


def install_fonts():
    print_info("Checking Hack Nerd Font...")
    if sys.platform == "darwin":
        user_font = Path.home() / "Library" / "Fonts" / "HackNerdFont-Regular.ttf"
        system_font = Path("/Library/Fonts/HackNerdFont-Regular.ttf")
        if user_font.exists() or system_font.exists():
            print_success("Hack Nerd Font is already installed.")
            return

        brew_bin = get_brew_bin()
        if brew_bin:
            print_info("Installing font-hack-nerd-font via Homebrew Cask...")
            ok, out, err, _ = run_cmd([brew_bin, "install", "--cask", "font-hack-nerd-font"])
            if ok or user_font.exists():
                print_success("Hack Nerd Font installed successfully.")
            else:
                print_warn(f"Cask install for font-hack-nerd-font returned: {err or out}")
        return

    if sys.platform == "win32":
        local_app_data = os.environ.get("LOCALAPPDATA", "")
        user_fonts_dir = Path(local_app_data) / "Microsoft" / "Windows" / "Fonts"
        system_fonts_dir = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"

        if (user_fonts_dir / "HackNerdFont-Regular.ttf").exists() or (system_fonts_dir / "HackNerdFont-Regular.ttf").exists():
            print_success("Hack Nerd Font is already installed.")
            return

        print_info("Downloading Hack Nerd Font from Nerd Fonts GitHub releases (user scope, no UAC)...")
        url = "https://github.com/ryanoasis/nerd-fonts/releases/latest/download/Hack.zip"
        try:
            import ctypes
            import winreg

            user_fonts_dir.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory() as tmp_dir:
                zip_path = Path(tmp_dir) / "Hack.zip"
                urllib.request.urlretrieve(url, zip_path)
                installed_count = 0
                with zipfile.ZipFile(zip_path, "r") as zf:
                    with winreg.OpenKey(
                        winreg.HKEY_CURRENT_USER,
                        r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts",
                        0,
                        winreg.KEY_SET_VALUE,
                    ) as key:
                        for member in zf.namelist():
                            if member.lower().endswith(".ttf") and "windows compatible" not in member.lower():
                                font_filename = Path(member).name
                                dest_font = user_fonts_dir / font_filename
                                with zf.open(member) as src, open(dest_font, "wb") as dst:
                                    shutil.copyfileobj(src, dst)
                                reg_name = f"{dest_font.stem} (TrueType)"
                                winreg.SetValueEx(key, reg_name, 0, winreg.REG_SZ, str(dest_font))
                                ctypes.windll.gdi32.AddFontResourceW(str(dest_font))
                                installed_count += 1

                # Notify applications of new fonts
                ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x001D, 0, 0, 0x0002, 5000, None)
                print_success(f"Installed {installed_count} Hack Nerd Font files into {user_fonts_dir}.")
        except Exception as e:
            print_warn(f"Could not install Hack Nerd Font on Windows: {e}")
        return

    if sys.platform == "linux":
        fonts_dir = Path.home() / ".local" / "share" / "fonts" / "HackNerdFont"
        if (fonts_dir / "HackNerdFont-Regular.ttf").exists():
            print_success("Hack Nerd Font is already installed.")
            return
        try:
            fonts_dir.mkdir(parents=True, exist_ok=True)
            url = "https://github.com/ryanoasis/nerd-fonts/releases/latest/download/Hack.zip"
            with tempfile.TemporaryDirectory() as tmp_dir:
                zip_path = Path(tmp_dir) / "Hack.zip"
                urllib.request.urlretrieve(url, zip_path)
                with zipfile.ZipFile(zip_path, "r") as zf:
                    for member in zf.namelist():
                        if member.lower().endswith(".ttf"):
                            dest_font = fonts_dir / Path(member).name
                            with zf.open(member) as src, open(dest_font, "wb") as dst:
                                shutil.copyfileobj(src, dst)
            run_cmd(["fc-cache", "-fv"])
            print_success("Hack Nerd Font installed successfully.")
        except Exception as e:
            print_warn(f"Could not install Hack Nerd Font on Linux: {e}")


def install_windows_apps():
    if sys.platform != "win32":
        return

    print_info("Checking Windows Productivity Apps (Microsoft PowerToys)...")
    local_app_data = os.environ.get("LOCALAPPDATA", "")
    has_powertoys = (
        os.path.exists(os.path.join(local_app_data, "PowerToys", "PowerToys.exe"))
        or os.path.exists(r"C:\Program Files\PowerToys\PowerToys.exe")
        or os.path.exists(os.path.join(local_app_data, "PowerToys", "bin"))
    )
    if has_powertoys:
        print_success("Microsoft PowerToys is already installed.")
    else:
        winget_install("Microsoft.PowerToys", "Microsoft PowerToys")


def install_claude_cli(mise_bin: str | None = None):
    print_info("Checking Claude Code CLI...")
    if shutil.which("claude"):
        ok, out, _, _ = run_cmd(["claude", "--version"])
        print_success(f"Claude Code CLI is already installed ({out if ok else 'claude'}).")
        return

    cmd = [mise_bin, "exec", "--", "npm", "install", "-g", "@anthropic-ai/claude-code"] if mise_bin else ["npm", "install", "-g", "@anthropic-ai/claude-code"]
    print_info("Installing Claude Code CLI via npm...")
    ok, out, err, _ = run_cmd(cmd)
    if ok:
        if mise_bin:
            run_cmd([mise_bin, "reshim"])
        print_success("Claude Code CLI installed successfully.")
    else:
        print_warn(f"Could not install Claude Code CLI: {err or out}")


def _exe_name(name: str) -> str:
    return f"{name}.exe" if sys.platform == "win32" else name


def install_herdr(mise_bin: str | None = None):
    print_info("Checking Herdr...")
    home = Path.home()
    target_bin = home / "bin" / _exe_name("herdr")
    bin_in_path = shutil.which("herdr")

    if bin_in_path or target_bin.exists():
        bin_file = str(bin_in_path or target_bin)
        ok, out, _, _ = run_cmd([bin_file, "--version"])
        if ok:
            print_success(f"herdr is already installed ({out})")
            return

    if sys.platform != "win32":
        fm_herdr_installer = home / ".firstmate" / "bin" / "fm-install-herdr.sh"
        if fm_herdr_installer.exists():
            print_info("Installing Herdr via firstmate installer...")
            ok, _, _, _ = run_cmd(["bash", str(fm_herdr_installer), str(home / "bin")])
            if ok or target_bin.exists():
                print_success("herdr installed successfully to ~/bin/herdr")
                return

    cmd = [mise_bin, "exec", "--", "npm", "install", "-g", "herdr"] if mise_bin else ["npm", "install", "-g", "herdr"]
    print_info("Installing herdr globally via npm...")
    ok, out, err, _ = run_cmd(cmd)
    if ok or shutil.which("herdr"):
        print_success("herdr installed successfully via npm.")
    else:
        print_warn(f"Could not install herdr: {err or out}")


def install_no_mistakes(mise_bin: str | None = None):
    print_info("Checking no-mistakes...")
    home = Path.home()
    exe = _exe_name("no-mistakes")
    target_bin = home / "bin" / exe
    bin_in_path = shutil.which("no-mistakes")

    if bin_in_path or target_bin.exists():
        bin_file = str(bin_in_path or target_bin)
        ok, out, _, _ = run_cmd([bin_file, "--version"])
        if ok:
            print_success(f"no-mistakes is already installed ({out})")
            return

    no_mistakes_bin = home / ".no-mistakes" / "bin" / exe
    if sys.platform != "win32" and not no_mistakes_bin.exists():
        print_info("Installing no-mistakes via official script...")
        run_cmd("curl -fsSL https://raw.githubusercontent.com/kunchenguid/no-mistakes/main/docs/install.sh | sh", shell=True)

    go_bin = home / "go" / "bin" / exe
    if not no_mistakes_bin.exists():
        go_cmd = [mise_bin, "exec", "--", "go", "install", "github.com/kunchenguid/no-mistakes/cmd/no-mistakes@latest"] if mise_bin else ["go", "install", "github.com/kunchenguid/no-mistakes/cmd/no-mistakes@latest"]
        print_info("Building no-mistakes via `go install`...")
        run_cmd(go_cmd)

    src_bin = no_mistakes_bin if no_mistakes_bin.exists() else (go_bin if go_bin.exists() else None)
    if src_bin:
        target_bin.parent.mkdir(parents=True, exist_ok=True)
        if target_bin.exists() or target_bin.is_symlink():
            target_bin.unlink(missing_ok=True)
        shutil.copy2(src_bin, target_bin)
        if sys.platform != "win32":
            target_bin.chmod(target_bin.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        print_success(f"Installed no-mistakes binary to {target_bin}")
    else:
        print_warn("no-mistakes installation could not be verified automatically.")


def install_gnhf(mise_bin: str | None = None):
    print_info("Checking gnhf...")
    if shutil.which("gnhf"):
        ok, out, _, _ = run_cmd(["gnhf", "--version"])
        if ok:
            print_success(f"gnhf is already installed ({out})")
            return

    cmd = [mise_bin, "exec", "--", "npm", "install", "-g", "gnhf"] if mise_bin else ["npm", "install", "-g", "gnhf"]
    print_info("Installing gnhf globally via npm...")
    ok, out, err, _ = run_cmd(cmd)
    if ok or shutil.which("gnhf"):
        print_success("gnhf installed successfully via npm.")
    else:
        print_warn(f"Could not install gnhf via npm: {err or out}")


def install_treehouse(mise_bin: str | None = None):
    print_info("Checking treehouse...")
    home = Path.home()
    exe = _exe_name("treehouse")
    target_bin = home / "bin" / exe
    go_bin = home / "go" / "bin" / exe
    bin_in_path = shutil.which("treehouse")

    if bin_in_path or target_bin.exists() or go_bin.exists():
        bin_file = str(target_bin if target_bin.exists() else (bin_in_path or go_bin))
        ok, out, _, _ = run_cmd([bin_file, "--version"])
        if ok:
            if go_bin.exists() and not target_bin.exists():
                target_bin.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(go_bin, target_bin)
                if sys.platform != "win32":
                    target_bin.chmod(target_bin.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
            print_success(f"treehouse is already installed ({out})")
            return

    go_cmd = [mise_bin, "exec", "--", "go", "install", "github.com/kunchenguid/treehouse@latest"] if mise_bin else ["go", "install", "github.com/kunchenguid/treehouse@latest"]
    print_info("Building treehouse via `go install`...")
    run_cmd(go_cmd)

    if sys.platform != "win32" and not go_bin.exists():
        print_info("Installing treehouse via official script...")
        run_cmd("curl -fsSL https://kunchenguid.github.io/treehouse/install.sh | sh", shell=True)

    alt_bin = home / ".treehouse" / "bin" / exe
    src_bin = go_bin if go_bin.exists() else (alt_bin if alt_bin.exists() else None)
    if src_bin:
        target_bin.parent.mkdir(parents=True, exist_ok=True)
        if target_bin.exists() or target_bin.is_symlink():
            target_bin.unlink(missing_ok=True)
        shutil.copy2(src_bin, target_bin)
        if sys.platform != "win32":
            target_bin.chmod(target_bin.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        print_success(f"Installed treehouse binary to {target_bin}")
    else:
        print_warn("treehouse installation could not be verified automatically.")


def install_firstmate():
    print_info("Checking firstmate...")
    home = Path.home()
    firstmate_dir = home / ".firstmate"

    if firstmate_dir.exists():
        print_info("Updating firstmate repository at ~/.firstmate...")
        ok, out, err, _ = run_cmd(["git", "-C", str(firstmate_dir), "pull"])
        if ok or "Already up to date" in out or "Already up to date" in err:
            print_success("firstmate repository is up to date at ~/.firstmate")
        else:
            print_warn(f"git pull in ~/.firstmate returned: {err or out}")
    else:
        print_info("Cloning firstmate repository to ~/.firstmate...")
        ok, out, err, _ = run_cmd(["git", "clone", "https://github.com/kunchenguid/firstmate", str(firstmate_dir)])
        if ok or firstmate_dir.exists():
            print_success("firstmate repository cloned to ~/.firstmate")
        else:
            print_error(f"Failed to clone firstmate: {err or out}")

    bin_dir = home / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        target_bin = bin_dir / "firstmate.cmd"
        target_bin.write_text('@echo off\r\ncd /d "%USERPROFILE%\\.firstmate" && claude %*\r\n', encoding="utf-8")
    else:
        target_bin = bin_dir / "firstmate"
        target_bin.write_text('#!/bin/sh\ncd "$HOME/.firstmate" && exec claude "$@"\n', encoding="utf-8")
        target_bin.chmod(target_bin.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    print_success(f"Installed firstmate launcher command at {target_bin}")


def install_opensuperwhisper():
    if sys.platform != "darwin":
        return

    print_info("Checking OpenSuperWhisper...")
    has_app = os.path.exists("/Applications/OpenSuperWhisper.app")

    if not has_app:
        brew_bin = get_brew_bin()
        if brew_bin:
            print_info("Installing OpenSuperWhisper via Homebrew Cask...")
            ok, out, err, _ = run_cmd([brew_bin, "install", "--cask", "opensuperwhisper"])
            if ok or os.path.exists("/Applications/OpenSuperWhisper.app"):
                print_success("OpenSuperWhisper installed successfully.")
            else:
                print_error(f"Failed to install OpenSuperWhisper: {err or out}")
        else:
            print_error("Homebrew is required to install OpenSuperWhisper on macOS.")
    else:
        print_success("OpenSuperWhisper.app is already installed in /Applications.")

    if os.path.exists("/Applications/OpenSuperWhisper.app"):
        print_info("Configuring OpenSuperWhisper language support (English & Brazilian Portuguese auto-detection)...")
        run_cmd(["defaults", "write", "ru.starmel.OpenSuperWhisper", "whisperLanguage", "-string", "auto"])
        print_success("Configured OpenSuperWhisper language setting ('auto' for English & Brazilian Portuguese).")

        run_cmd(["open", "-a", "OpenSuperWhisper"])

        ok, out, _, _ = run_cmd(["osascript", "-e", 'tell application "System Events" to get name of every login item'])
        existing_items = [item.strip() for item in out.split(",")] if ok else []

        if "OpenSuperWhisper" in existing_items:
            print_success("OpenSuperWhisper is already configured in macOS startup login items.")
        else:
            apple_script = (
                'tell application "System Events" to make new login item '
                'at end with properties {path:"/Applications/OpenSuperWhisper.app", hidden:false}'
            )
            ok_item, _, err_item, _ = run_cmd(["osascript", "-e", apple_script])
            if ok_item:
                print_success("Added OpenSuperWhisper to macOS startup login items.")
            else:
                print_warn(f"Could not add OpenSuperWhisper to login items: {err_item}")


def setup_mac_apps():
    if sys.platform != "darwin":
        return

    print_info("Checking macOS Productivity Apps (Maccy & Rectangle)...")
    brew_bin = get_brew_bin()
    if not brew_bin:
        print_warn("Homebrew not found. Cannot install Maccy/Rectangle casks.")
        return

    casks = ["maccy", "rectangle"]
    for cask in casks:
        app_name = cask.capitalize()
        app_path = Path(f"/Applications/{app_name}.app")
        if not app_path.exists():
            print_info(f"Installing {app_name} via Homebrew Cask...")
            ok, out, err, _ = run_cmd([brew_bin, "install", "--cask", cask])
            if ok:
                print_success(f"{app_name} installed successfully.")
            else:
                print_warn(f"Cask install for {app_name} returned: {err or out}")
        else:
            print_success(f"{app_name}.app is already installed in /Applications.")

    for app in ["Maccy", "Rectangle"]:
        run_cmd(["open", "-a", app])

    print_info("Configuring startup login items for Maccy & Rectangle...")
    ok, out, _, _ = run_cmd(["osascript", "-e", 'tell application "System Events" to get name of every login item'])
    existing_items = [item.strip() for item in out.split(",")] if ok else []

    for app in ["Maccy", "Rectangle"]:
        if app in existing_items:
            print_success(f"{app} is already configured in macOS startup login items.")
        else:
            app_path = f"/Applications/{app}.app"
            if os.path.exists(app_path):
                apple_script = (
                    f'tell application "System Events" to make new login item '
                    f'at end with properties {{path:"{app_path}", hidden:false}}'
                )
                ok_item, _, err_item, _ = run_cmd(["osascript", "-e", apple_script])
                if ok_item:
                    print_success(f"Added {app} to macOS startup login items.")
                else:
                    print_warn(f"Could not add {app} to login items: {err_item}")


def main():
    configure_terminal()
    parser = argparse.ArgumentParser(description="Cross-platform developer tools and apps installer.")
    parser.add_argument(
        "--agents",
        choices=["antigravity", "claude", "both"],
        default="antigravity",
        help="Selected AI coding assistant(s).",
    )
    parser.add_argument(
        "--with-kunchenguid",
        action="store_true",
        help="Install optional Kunchenguid multi-agent toolsuite (Firstmate, Treehouse, No-Mistakes, GNHF, Herdr).",
    )
    args = parser.parse_args()

    install_git()
    mise_bin = install_mise_and_runtimes()
    install_gh(mise_bin)
    install_wsl()
    install_docker()
    install_dbeaver()
    install_wezterm()
    install_fonts()
    install_windows_apps()
    install_opensuperwhisper()
    setup_mac_apps()

    if args.agents in ("claude", "both"):
        install_claude_cli(mise_bin)

    if args.with_kunchenguid:
        install_firstmate()
        install_herdr(mise_bin)
        install_no_mistakes(mise_bin)
        install_gnhf(mise_bin)
        install_treehouse(mise_bin)
    else:
        print_info("Skipping optional Kunchenguid multi-agent suite (pass --with-kunchenguid to install).")


    if PENDING_ADMIN_INSTALLS or PENDING_ADMIN_TASKS:
        print()
        print_warn("Some Windows steps require Administrator (UAC) privileges. Re-run `.\\bootstrap.ps1` in an Administrator PowerShell to complete:")
        for name, _ in PENDING_ADMIN_TASKS:
            print(f"    - {name}")
        for pkg_id, name in PENDING_ADMIN_INSTALLS:
            print(f"    - {name} ({pkg_id})")

    if REBOOT_REQUIRED_REASONS:
        print()
        print_warn("Restart Windows before launching Docker Desktop to complete:")
        for reason in REBOOT_REQUIRED_REASONS:
            print(f"    - {reason}")


if __name__ == "__main__":
    main()
