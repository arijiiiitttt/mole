#!/usr/bin/env sh
# mole — one-click installer for Linux and macOS.
#   ./install.sh              install (or repair/update)
#   ./install.sh --uninstall  remove everything it created
# Safe to run twice. Needs Python 3.9+ with the standard `venv` module. No root required.
#
# Where things go:   the program  -> ~/.local/share/mole/venv   (private environment)
#                    the command  -> a user-writable directory that is ALREADY on your PATH if there is
#                                    one (works immediately), otherwise ~/.local/bin + a PATH line in
#                                    the config file of YOUR shell (zsh / bash / fish).
set -eu

HERE=$(cd "$(dirname "$0")" && pwd)
PREFIX="${MOLE_HOME:-$HOME/.local/share/mole}"
MARK_BEGIN="# >>> mole >>>"
MARK_END="# <<< mole <<<"
FISH_FILE="$HOME/.config/fish/conf.d/mole.fish"

say()  { printf '\033[1;33m==>\033[0m %s\n' "$*"; }
ok()   { printf '\033[1;32m ✓\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m ! \033[0m%s\n' "$*"; }
fail() { printf '\033[1;31m ✗ %s\033[0m\n' "$*" >&2; exit 1; }

# a user-writable dir that is already on PATH (so no shell config edits are needed), else ~/.local/bin
pick_bin() {
  if [ -n "${MOLE_BIN:-}" ]; then printf '%s' "$MOLE_BIN"; return; fi
  old=$IFS; IFS=:
  for d in $PATH; do
    case "$d" in
      "$HOME/.local/bin"|"$HOME/bin"|"$HOME/.bin"|/opt/homebrew/bin|/usr/local/bin)
        if [ -d "$d" ] && [ -w "$d" ]; then IFS=$old; printf '%s' "$d"; return; fi ;;
    esac
  done
  IFS=$old
  printf '%s' "$HOME/.local/bin"
}

# shell config files to put the PATH line in: the login shell's own file (created if missing) + any others that exist
path_targets() {
  name=$(basename "${SHELL:-sh}")
  case "$name" in
    zsh)  t="$HOME/.zshrc" ;;
    bash) t="$HOME/.bashrc"
          if [ -f "$HOME/.bash_profile" ]; then t="$t $HOME/.bash_profile"; else t="$t $HOME/.profile"; fi ;;
    fish) t="" ;;
    *)    t="$HOME/.profile" ;;
  esac
  for f in "$HOME/.zshrc" "$HOME/.bashrc" "$HOME/.profile"; do
    [ -f "$f" ] && case " $t " in *" $f "*) ;; *) t="$t $f" ;; esac
  done
  printf '%s' "$t"
}

write_block() {   # $1 = file, $2 = bin dir
  mkdir -p "$(dirname "$1")"; touch "$1"
  grep -q "$MARK_BEGIN" "$1" 2>/dev/null && return 0
  {
    printf '\n%s\n' "$MARK_BEGIN"
    printf 'case ":$PATH:" in *":%s:"*) ;; *) export PATH="%s:$PATH" ;; esac\n' "$2" "$2"
    printf '%s\n' "$MARK_END"
  } >> "$1"
}

remove_blocks() {
  for f in "$HOME/.zshrc" "$HOME/.bashrc" "$HOME/.bash_profile" "$HOME/.profile"; do
    if [ -f "$f" ] && grep -q "$MARK_BEGIN" "$f" 2>/dev/null; then
      tmp=$(mktemp)
      awk -v b="$MARK_BEGIN" -v e="$MARK_END" '$0==b{skip=1} !skip{print} $0==e{skip=0}' "$f" > "$tmp" && cat "$tmp" > "$f"
      rm -f "$tmp"
    fi
  done
  rm -f "$FISH_FILE"
}

# ───────────────────────────── uninstall ─────────────────────────────
if [ "${1:-}" = "--uninstall" ]; then
  say "Removing mole"
  old=$IFS; IFS=:
  for d in $PATH "$HOME/.local/bin" "${MOLE_BIN:-}"; do
    [ -n "$d" ] && [ -L "$d/mole" ] && case "$(readlink "$d/mole")" in "$PREFIX"/*) rm -f "$d/mole" ;; esac
  done
  IFS=$old
  rm -rf "$PREFIX"
  remove_blocks
  ok "mole removed (your projects and ~/.cache/mole were not touched)"
  exit 0
fi

[ -f "$HERE/pyproject.toml" ] || fail "Run this from the unpacked mole folder (pyproject.toml not found next to it)."

# ───────────────────────────── python ─────────────────────────────
say "Looking for Python 3.9+"
PY=""
for c in python3 python3.13 python3.12 python3.11 python3.10 python3.9 python; do
  if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' 2>/dev/null; then
    PY="$c"; break
  fi
done
[ -n "$PY" ] || fail "Python 3.9 or newer is required. Install it (macOS: 'brew install python' or python.org; Debian/Ubuntu: 'sudo apt install python3 python3-venv') and run this again."
ok "using $($PY --version 2>&1) at $(command -v $PY)"

say "Creating an isolated environment in $PREFIX/venv"
mkdir -p "$PREFIX"
if ! "$PY" -m venv --clear "$PREFIX/venv" >/dev/null 2>&1; then
  rm -rf "$PREFIX/venv"
  fail "Could not create a virtual environment. On Debian/Ubuntu run: sudo apt install python3-venv — then run this again."
fi

say "Installing mole (a few seconds)"
"$PREFIX/venv/bin/python" -m pip install --quiet --disable-pip-version-check --upgrade "$HERE" \
  || fail "pip could not install mole. Check your internet connection (it only fetches the build tool 'setuptools')."

# ───────────────────────────── the command ─────────────────────────────
BIN=$(pick_bin)
mkdir -p "$BIN"
ln -sf "$PREFIX/venv/bin/mole" "$BIN/mole"
ok "command installed: $BIN/mole"

if ! "$PREFIX/venv/bin/python" -c 'import curses' 2>/dev/null; then
  warn "this Python has no \`curses\` module: \`mole tui\` won't work (everything else will)."
fi

ON_PATH=1
case ":$PATH:" in *":$BIN:"*) ;; *) ON_PATH=0 ;; esac
if [ "$ON_PATH" = 0 ]; then
  say "$BIN is not on your PATH yet — adding it for your shell ($(basename "${SHELL:-sh}"))"
  if [ "$(basename "${SHELL:-sh}")" = "fish" ]; then
    mkdir -p "$(dirname "$FISH_FILE")"
    printf 'contains "%s" $PATH; or set -gx PATH "%s" $PATH\n' "$BIN" "$BIN" > "$FISH_FILE"
    ok "wrote $FISH_FILE"
  fi
  for f in $(path_targets); do
    write_block "$f" "$BIN"
    ok "updated $f"
  done
fi

# ───────────────────────────── verify like a brand-new terminal ─────────────────────────────
VER=$("$BIN/mole" --version 2>/dev/null) || fail "mole was installed but did not start. Run '$BIN/mole doctor' to see why."
ok "$VER"
SH="${SHELL:-/bin/sh}"
FOUND=$(env -i HOME="$HOME" USER="${USER:-}" SHELL="$SH" TERM=dumb PATH=/usr/bin:/bin "$SH" -lic 'command -v mole' 2>/dev/null | tail -n 1 || true)
case "$FOUND" in
  */mole) ok "a fresh $(basename "$SH") terminal finds it at $FOUND" ;;
  *)
    if [ "$ON_PATH" = 1 ]; then
      ok "$BIN is already on your PATH"
    else
      warn "I could not confirm that a NEW terminal will find mole. Use it right now with:"
      printf '      export PATH="%s:$PATH"\n' "$BIN"
      printf '    or call it by full path: %s/mole      (diagnose with: %s/mole doctor)\n' "$BIN" "$BIN"
    fi ;;
esac

printf '\n  Open a NEW terminal, then:   cd your-project && mole tui\n'
printf '  Problems?  mole doctor        Update: run ./install.sh again        Remove: ./install.sh --uninstall\n\n'
if [ "$ON_PATH" = 0 ]; then
  printf '  (this terminal window only: run  export PATH="%s:$PATH"  or just open a new window)\n\n' "$BIN"
fi
