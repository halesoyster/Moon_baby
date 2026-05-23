#!/usr/bin/env bash
# moon_baby — wrapper that loads env from Keychain then runs the brief script.
#
# Invoked by:
#   - launchd (com.moon-baby.morning-brief.plist) — daily at 9am
#   - Manually for testing: bash scripts/run_morning_brief.sh
#
# Logs go to ~/Library/Logs/moon-baby/morning-brief.log (rotated externally).

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LOG_DIR="${HOME}/Library/Logs/moon-baby"
LOG_FILE="${LOG_DIR}/morning-brief.log"

mkdir -p "${LOG_DIR}"

{
  echo "──────────────────────────────────────────────"
  echo "[$(date -Iseconds)] morning_brief run starting"
  echo "  REPO_ROOT=${REPO_ROOT}"

  cd "${REPO_ROOT}"

  # Source Keychain-backed env (CLAUDE_API_KEY etc.). load_env.sh refuses
  # to run if executed instead of sourced; we source here so its exports
  # land in this shell.
  # shellcheck source=./load_env.sh
  source "${REPO_ROOT}/scripts/load_env.sh"

  # Prefer the project's venv if it exists; fall back to system python.
  PYTHON="python3"
  if [[ -x "${REPO_ROOT}/.venv/bin/python" ]]; then
    PYTHON="${REPO_ROOT}/.venv/bin/python"
  elif [[ -x "${REPO_ROOT}/venv/bin/python" ]]; then
    PYTHON="${REPO_ROOT}/venv/bin/python"
  fi
  echo "  PYTHON=${PYTHON}"

  # Default flags when invoked without args (i.e. by launchd at 9am):
  # email the brief and skip opening a browser window. Manual invocations
  # that pass their own args override these defaults.
  if [[ "$#" -eq 0 ]]; then
    set -- --email --no-open
  fi

  "${PYTHON}" "${REPO_ROOT}/scripts/morning_brief.py" "$@"

  echo "[$(date -Iseconds)] morning_brief run complete"
} >> "${LOG_FILE}" 2>&1
