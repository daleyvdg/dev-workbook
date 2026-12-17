#!/usr/bin/env bash
# Run every tests/test-*.sh, test-*.py and test-*.mjs (node --test) and report a combined result.
#
# Usage:
#   tests/run.sh              # run all suites
#   tests/run.sh vault-push   # run suites whose name matches
#
# Exits non-zero if any suite fails. Tier-1 suites are expected to fail until the
# corresponding Pre-Release Plan items are fixed; that is the point of committing them first.

set -u

cd "$(dirname "$0")/.." || exit 2

# The suites call python3. On Windows that name is often the Microsoft Store alias, which runs
# nothing, while python or py is the real one: put a python3 for it first on PATH for this run.
export PYTHONUTF8="${PYTHONUTF8:-1}"
# Git Bash: `ln -s` makes a real symlink (Windows allows them with Developer Mode on) or fails,
# never the silent copy it makes by default.
case "$(uname -s)" in MINGW*|MSYS*) export MSYS="${MSYS:+$MSYS }winsymlinks:nativestrict" ;; esac
works() { "$1" -c 'import sys; sys.exit(sys.version_info[0] < 3)' >/dev/null 2>&1; }
if ! works python3; then
  for py in python py; do
    if works "$py"; then
      shim="$(mktemp -d "${TMPDIR:-/tmp}/devwb-python3.XXXXXX")" || exit 2
      trap 'rm -rf "$shim"' EXIT
      real="$(command -v "$py")"
      printf '#!/bin/sh\nexec "%s" "$@"\n' "$real" > "$shim/python3"
      chmod +x "$shim/python3"
      PATH="$shim:$PATH"
      printf 'note: python3 does not run here; using %s as python3\n' "$real"
      break
    fi
  done
fi

filter="${1-}"
suites=()
for f in tests/test-*.sh tests/test-*.py tests/test-*.mjs; do
  [ -e "$f" ] || continue
  if [ -n "$filter" ]; then
    case "$f" in *"$filter"*) suites+=("$f") ;; esac
  else
    suites+=("$f")
  fi
done

if [ "${#suites[@]}" -eq 0 ]; then
  printf 'no suites matched %s\n' "${filter:-(all)}" >&2
  exit 2
fi

# Syntax-check everything first — a suite that cannot parse is a harness bug, not a finding.
rc=0
for f in tests/lib.sh "${suites[@]}"; do
  case "$f" in
    *.py) python3 -c "import ast,sys;ast.parse(open(sys.argv[1]).read())" "$f" \
            || { printf 'syntax error: %s\n' "$f" >&2; rc=2; } ;;
    *.mjs) ! command -v node >/dev/null 2>&1 || node --check "$f" \
            || { printf 'syntax error: %s\n' "$f" >&2; rc=2; } ;;
    *)    bash -n "$f" || { printf 'syntax error: %s\n' "$f" >&2; rc=2; } ;;
  esac
done
[ "$rc" -eq 0 ] || exit "$rc"

if command -v shellcheck >/dev/null 2>&1; then
  shellcheck -S warning hooks/*.sh tests/*.sh || rc=1
else
  printf 'note: shellcheck not installed, skipping lint\n'
fi

failed=()
for f in "${suites[@]}"; do
  case "$f" in
    *.py) python3 "$f" || failed+=("$f") ;;
    *.mjs)
      if command -v node >/dev/null 2>&1; then
        node --test "$f" || failed+=("$f")
      else
        printf 'note: node not installed, skipping %s\n' "$f"
      fi ;;
    *)    bash "$f"    || failed+=("$f") ;;
  esac
done

printf '\n════════════════════════════════════════\n'
if [ "${#failed[@]}" -eq 0 ]; then
  printf '\033[32mall suites passed\033[0m\n'
  exit "$rc"
fi
printf '\033[31m%d suite(s) failed:\033[0m\n' "${#failed[@]}"
for f in "${failed[@]}"; do printf '  - %s\n' "$f"; done
exit 1
