#!/usr/bin/env bash
# moon_baby — install the morning brief as a macOS LaunchAgent.
#
# What this does:
#   1. Reads the template plist from scripts/com.moon-baby.morning-brief.plist
#   2. Substitutes __REPO_ROOT__ and __HOME__ with absolute paths
#   3. Writes the rendered plist to ~/Library/LaunchAgents/
#   4. Loads it with launchctl so it fires daily at 9am
#
# Idempotent — safe to re-run. Unloads any existing version before reloading.
#
# Uninstall:
#   launchctl unload ~/Library/LaunchAgents/com.moon-baby.morning-brief.plist
#   rm ~/Library/LaunchAgents/com.moon-baby.morning-brief.plist

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TEMPLATE="${REPO_ROOT}/scripts/com.moon-baby.morning-brief.plist"
TARGET_DIR="${HOME}/Library/LaunchAgents"
TARGET="${TARGET_DIR}/com.moon-baby.morning-brief.plist"
LOG_DIR="${HOME}/Library/Logs/moon-baby"

if [[ ! -f "${TEMPLATE}" ]]; then
    echo "✗ template not found at ${TEMPLATE}" >&2
    exit 1
fi

mkdir -p "${TARGET_DIR}" "${LOG_DIR}"

# Unload existing version if present (ignore errors — it may not be loaded)
if [[ -f "${TARGET}" ]]; then
    echo "  unloading existing LaunchAgent…"
    launchctl unload "${TARGET}" 2>/dev/null || true
fi

# Substitute placeholders and write
echo "  rendering plist with REPO_ROOT=${REPO_ROOT}"
sed \
    -e "s|__REPO_ROOT__|${REPO_ROOT}|g" \
    -e "s|__HOME__|${HOME}|g" \
    "${TEMPLATE}" > "${TARGET}"

# Load
echo "  loading LaunchAgent…"
launchctl load "${TARGET}"

# Verify it's registered
if launchctl list | grep -q "com.moon-baby.morning-brief"; then
    echo "✓ installed."
    echo ""
    echo "  Plist:     ${TARGET}"
    echo "  Logs:      ${LOG_DIR}/morning-brief.log"
    echo "  Fires:     daily at 9:00am local time"
    echo "  Test now:  bash ${REPO_ROOT}/scripts/run_morning_brief.sh"
    echo "  Uninstall: launchctl unload ${TARGET} && rm ${TARGET}"
else
    echo "✗ launchctl load reported success, but agent not found in launchctl list" >&2
    exit 1
fi
