# moon_baby — load secrets from macOS Keychain into the current shell.
#
# MUST be sourced, not executed, so `export` lands in the caller's shell:
#   source scripts/load_env.sh
#
# Reads the list of expected variables from .env.example (so adding a new
# var only requires updating that template). For each var, looks up
# Keychain entry { account=moon_baby, service=$var } and exports it.
#
# Vars missing from Keychain are reported but don't abort the script —
# useful when only some entries have been migrated.
#
# Production (Render): not used. Render injects env vars directly.

# Refuse to run if invoked instead of sourced — exports would otherwise
# vanish with the subshell.
if [[ "${BASH_SOURCE[0]:-$0}" == "${0}" ]] && [[ -z "${ZSH_EVAL_CONTEXT:-}" ]]; then
    echo "✗ load_env.sh must be sourced, not executed:" >&2
    echo "    source scripts/load_env.sh" >&2
    exit 1
fi

_ACCOUNT="moon_baby"
_TEMPLATE=".env.example"

if [[ ! -f "$_TEMPLATE" ]]; then
    echo "✗ $_TEMPLATE not found — run from repo root" >&2
    return 1 2>/dev/null || exit 1
fi

if ! command -v security >/dev/null 2>&1; then
    echo "✗ macOS \`security\` CLI not found — this script is macOS-only" >&2
    return 1 2>/dev/null || exit 1
fi

_loaded=0
_missing=()

# Extract just the KEY names from .env.example (lines like FOO=...)
while IFS= read -r _key; do
    _value="$(security find-generic-password -a "$_ACCOUNT" -s "$_key" -w 2>/dev/null || true)"
    if [[ -n "$_value" ]]; then
        export "$_key=$_value"
        _loaded=$((_loaded + 1))
    else
        _missing+=("$_key")
    fi
done < <(grep -E '^[A-Z_][A-Z0-9_]*=' "$_TEMPLATE" | cut -d= -f1)

echo "✓ Loaded $_loaded vars from Keychain (account: $_ACCOUNT)"
if [[ ${#_missing[@]} -gt 0 ]]; then
    echo "  Missing from Keychain: ${_missing[*]}"
    echo "  (run ./scripts/setup_keychain.sh to seed, or accept these as unset)"
fi

unset _ACCOUNT _TEMPLATE _loaded _missing _key _value
