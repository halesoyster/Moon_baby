#!/usr/bin/env bash
# moon_baby — one-time migration of .env values into macOS Keychain.
#
# Reads each KEY=value line from .env (or path passed as $1) and stores
# it as a generic-password entry under account "moon_baby", service "KEY".
# Idempotent (-U): re-running updates existing entries.
#
# After this completes successfully you can delete the .env file from disk;
# scripts/load_env.sh will repopulate the environment on demand.
#
# Usage:
#   ./scripts/setup_keychain.sh                # uses ./.env
#   ./scripts/setup_keychain.sh path/to/.env
#
# Safety:
#   - Values are passed via -w "$value", visible only to this process.
#   - The script never prints secret values.
#   - Run on macOS only (uses the `security` CLI).

set -euo pipefail

ENV_FILE="${1:-.env}"
ACCOUNT="moon_baby"

if [[ ! -f "$ENV_FILE" ]]; then
    echo "✗ $ENV_FILE not found" >&2
    exit 1
fi

if ! command -v security >/dev/null 2>&1; then
    echo "✗ macOS \`security\` CLI not found — this script is macOS-only" >&2
    exit 1
fi

echo "About to seed Keychain (account: $ACCOUNT) from: $ENV_FILE"
read -r -p "Proceed? [y/N] " confirm
if [[ "$confirm" != "y" && "$confirm" != "Y" ]]; then
    echo "Aborted."
    exit 0
fi

stored=0
skipped=0

while IFS= read -r line || [[ -n "$line" ]]; do
    # Skip blank lines and comments
    [[ -z "${line// }" ]] && continue
    [[ "$line" =~ ^[[:space:]]*# ]] && continue

    # Match KEY=value (KEY must be uppercase letters/digits/underscores)
    if [[ "$line" =~ ^([A-Z_][A-Z0-9_]*)=(.*)$ ]]; then
        key="${BASH_REMATCH[1]}"
        value="${BASH_REMATCH[2]}"

        # Strip surrounding quotes if present
        value="${value%\"}"; value="${value#\"}"
        value="${value%\'}"; value="${value#\'}"

        if [[ -z "$value" ]]; then
            echo "  - $key (empty value, skipped)"
            ((skipped++))
            continue
        fi

        security add-generic-password \
            -a "$ACCOUNT" \
            -s "$key" \
            -w "$value" \
            -U >/dev/null
        echo "  ✓ $key"
        ((stored++))
    fi
done < "$ENV_FILE"

echo
echo "Stored $stored entries, skipped $skipped."
echo "Verify with:  security find-generic-password -a $ACCOUNT -s SUPABASE_DB_URL"
echo "(returns metadata only; add -w to dump the value)"
