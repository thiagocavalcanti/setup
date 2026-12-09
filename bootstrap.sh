#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

echo ""
echo "========================================"
echo "  Personal System Setup - Unix Bootstrap"
echo "========================================"
echo ""

# 1. Ensure Git is installed
if command -v git >/dev/null 2>&1; then
  echo "  [OK] Git is already installed."
else
  echo "  -> Installing Git..."
  if [[ "$OSTYPE" == "darwin"* ]]; then
    if command -v brew >/dev/null 2>&1; then
      brew install git
    else
      xcode-select --install || true
    fi
  elif command -v apt-get >/dev/null 2>&1; then
    sudo apt-get update && sudo apt-get install -y git curl
  fi
fi

# 2. Ensure mise is installed
if command -v mise >/dev/null 2>&1; then
  echo "  [OK] mise is already installed."
else
  echo "  -> Installing mise..."
  if [[ "$OSTYPE" == "darwin"* ]] && command -v brew >/dev/null 2>&1; then
    brew install mise
  else
    curl -fsSL https://mise.run | sh
    export PATH="$HOME/.local/bin:$PATH"
  fi
fi

export PATH="$HOME/.local/share/mise/shims:$HOME/.local/bin:$PATH"

# 3. Provision Python via mise
echo "  -> Ensuring Python (latest) is installed and globally active via mise..."
mise use -g python@latest
mise reshim >/dev/null 2>&1 || true

# 4. Run setup.py using mise-managed Python
echo "  -> Launching setup.py via mise..."
exec mise exec -- python -u "$SCRIPT_DIR/setup.py" "$@"
