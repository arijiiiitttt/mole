#!/usr/bin/env sh
# mole — one-click installer for Linux and macOS.
#   ./install.sh              install (or update) into ~/.local/share/mole, command in ~/.local/bin
#   ./install.sh --uninstall  remove everything it created
# Safe to run twice. Needs Python 3.9+ (with the standard `venv` module). No root required.
set -eu

HERE=$(cd "$(dirname "$0")" && pwd)
PREFIX="${MOLE_HOME:-$HOME/.local/share/mole}"
BIN="${MOLE_BIN:-$HOME/.local/bin}"
MARK_BEGIN="# >>> mole >>>"
MARK_END="# <<< mole <<<"

say()  { printf '\033[1;33m==>\033[0m %s\n' "$*"; }
ok()   { printf '\033[1;32m ✓\033[0m %s\n' "$*"; }
fail() { printf '\033[1;31m ✗ %s\033[0m\n' "$*" >&2; exit 1; }

rc_files() {
  for f in "$HOME/.zshrc" "$HOME/.bashrc" "$HOME/.bash_profile" "$HOME/.profile"; do
    [ -f "$f" ] && echo "$f"
  done
}

if [ "${1:-}" = "--uninstall" ]; then
  say "Removing mole"
  rm -rf "$PREFIX"
  rm -f "$BIN/mole"
  for f in $(rc_files); do
    if grep -q "$MARK_BEGIN" "$f" 2>/dev/null; then
      tmp=$(mktemp)
      awk -v b="$MARK_BEGIN" -v e="$MARK_END" '$0==b{skip=1} !skip{print} $0==e{skip=0}' "$f" > "$tmp" && cat "$tmp" > "$f"
      rm -f "$tmp"
    fi
  done
  ok "mole removed (your projects and ~/.cache/mole were not touched)"
  exit 0
fi

[ -f "$HERE/pyproject.toml" ] || fail "Run this script from the unpacked mole folder (pyproject.toml not found next to it)."

say "Looking for Python 3.9+"
PY=""
for c in python3 python3.13 python3.12 python3.11 python3.10 python3.9 python; do
  if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' 2>/dev/null; then
    PY="$c"; break
  fi
done
[ -n "$PY" ] || fail "Python 3.9 or newer is required. Install it (macOS: 'brew install python', Debian/Ubuntu: 'sudo apt install python3 python3-venv') and run this again."
ok "using $($PY --version 2>&1) at $(command -v $PY)"

say "Creating an isolated environment in $PREFIX/venv"
mkdir -p "$PREFIX"
if ! "$PY" -m venv "$PREFIX/venv" >/dev/null 2>&1; then
  rm -rf "$PREFIX/venv"
  fail "Could not create a virtual environment. On Debian/Ubuntu run: sudo apt install python3-venv — then run this again."
fi

say "Installing mole (this takes a few seconds)"
"$PREFIX/venv/bin/python" -m pip install --quiet --disable-pip-version-check --upgrade "$HERE" \
  || fail "pip could not install mole. Check your internet connection (it only needs to fetch the build tool setuptools)."

mkdir -p "$BIN"
ln -sf "$PREFIX/venv/bin/mole" "$BIN/mole"
ok "installed: $BIN/mole"

if ! "$PREFIX/venv/bin/python" -c 'import curses' 2>/dev/null; then
  printf '\033[1;33m ! \033[0mthis Python has no `curses` module, so `mole tui` will not work (everything else will).\n'
fi

case ":$PATH:" in
  *":$BIN:"*) ;;
  *)
    say "Adding $BIN to your PATH"
    added=0
    for f in $(rc_files); do
      if ! grep -q "$MARK_BEGIN" "$f" 2>/dev/null; then
        printf '\n%s\nexport PATH="%s:$PATH"\n%s\n' "$MARK_BEGIN" "$BIN" "$MARK_END" >> "$f"
      fi
      added=1
    done
    if [ "$added" = 0 ]; then
      printf '\n%s\nexport PATH="%s:$PATH"\n%s\n' "$MARK_BEGIN" "$BIN" "$MARK_END" >> "$HOME/.profile"
    fi
    ok "PATH updated — open a NEW terminal (or run: export PATH=\"$BIN:\$PATH\")"
    ;;
esac

VER=$("$BIN/mole" --version 2>/dev/null) || fail "mole was installed but did not start."
ok "$VER is ready"
printf '\n  Try it:   cd your-project && mole tui\n  Update:   run ./install.sh again      Remove: ./install.sh --uninstall\n\n'
