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
#   launchctl bootout gui/$(id -u) ~/Library/LaunchAgents/com.moon-baby.morning-brief.plist
#   rm ~/Library/LaunchAgents/com.moon-baby.morning-brief.plist

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TEMPLATE="${REPO_ROOT}/scripts/com.moon-baby.morning-brief.plist"
TARGET_DIR="${HOME}/Library/LaunchAgents"
TARGET="${TARGET_DIR}/com.moon-baby.morning-brief.plist"
LOG_DIR="${HOME}/Library/Logs/moon-baby"
LABEL="com.moon-baby.morning-brief"
DOMAIN="gui/$(id -u)"

if [[ ! -f "${TEMPLATE}" ]]; then
    echo "✗ template not found at ${TEMPLATE}" >&2
    exit 1
fi

mkdir -p "${TARGET_DIR}" "${LOG_DIR}"

# Bootout existing version if present (ignore errors — it may not be loaded).
# Use the modern bootout API; `launchctl unload` silently no-ops on recent
# macOS for some plists and was the original install bug.
if launchctl print "${DOMAIN}/${LABEL}" >/dev/null 2>&1; then
    echo "  booting out existing LaunchAgent…"
    launchctl bootout "${DOMAIN}/${LABEL}" 2>/dev/null || true
fi

# Substitute placeholders and write
echo "  rendering plist with REPO_ROOT=${REPO_ROOT}"
sed \
    -e "s|__REPO_ROOT__|${REPO_ROOT}|g" \
    -e "s|__HOME__|${HOME}|g" \
    "${TEMPLATE}" > "${TARGET}"

# Bootstrap into the GUI domain (modern replacement for `launchctl load`).
echo "  bootstrapping LaunchAgent into ${DOMAIN}…"
launchctl bootstrap "${DOMAIN}" "${TARGET}"

# Verify it's registered
if launchctl print "${DOMAIN}/${LABEL}" >/dev/null 2>&1; then
    echo "✓ installed."
    echo ""
    echo "  Plist:     ${TARGET}"
    echo "  Logs:      ${LOG_DIR}/morning-brief.log"
    echo "  Fires:     daily at 9:00am local time"
    echo "  Test now:  bash ${REPO_ROOT}/scripts/run_morning_brief.sh"
    echo "  Uninstall: launchctl bootout ${DOMAIN}/${LABEL} && rm ${TARGET}"
else
    echo "✗ launchctl bootstrap reported success, but agent not found via launchctl print ${DOMAIN}/${LABEL}" >&2
    exit 1
fi
