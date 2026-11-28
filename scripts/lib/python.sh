# shellcheck shell=bash
# Sourced by the demo scripts: sets PY to a working Python 3 interpreter (as an array, since
# "py -3" is two words). Tries python3, then python, then the Windows launcher "py -3".
#
# Each candidate is actually run, not just looked up on PATH: on Windows, "python3" is often the
# Microsoft Store alias stub, which exists but is not an interpreter.

find_python() {
  local candidate
  for candidate in "python3" "python" "py -3"; do
    # shellcheck disable=SC2086  # word splitting is intended for "py -3"
    if command -v ${candidate%% *} >/dev/null 2>&1 \
      && $candidate -c 'import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)' >/dev/null 2>&1; then
      read -r -a PY <<<"$candidate"
      return 0
    fi
  done
  echo "ERROR: no Python 3.8+ found. Tried: python3, python, py -3." >&2
  echo "Install Python 3 (e.g. 'winget install -e --id Python.Python.3.12' on Windows) and re-run." >&2
  return 1
}

find_python || exit 1
