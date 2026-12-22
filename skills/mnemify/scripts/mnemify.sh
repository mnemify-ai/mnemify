#!/bin/sh
# Mnemify skill entry point (macOS / Linux).
#
#   sh mnemify.sh install [--update]   download the latest release, set it up,
#                                      and register its MCP server with the
#                                      agents on this computer
#   sh mnemify.sh connect [--agent claude|codex|cursor|all] [--dry-run]
#                                      (re-)register the MCP server only
#
# Everything after that happens through the MCP tools (`mnemify mcp`).
#
# Where the app goes: $MNEMIFY_APP_DIR, else a set-up checkout this skill sits
# in, else ~/.mnemify/app. Your notes and the compiled map are NOT stored
# there — see "Where your data lives" in the Mnemify README.
#
# POSIX sh. No bashisms.

set -eu

REPO_SLUG="mnemify-ai/mnemify"
SKILL_SCRIPTS=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)

# uv installs itself into one of these; a fresh shell may not have them on PATH.
for _d in "$HOME/.local/bin" "$HOME/.cargo/bin" /opt/homebrew/bin /usr/local/bin; do
    if [ -d "$_d" ]; then
        case ":$PATH:" in
            *":$_d:"*) ;;
            *) PATH="$_d:$PATH" ;;
        esac
    fi
done
export PATH

is_set_up() {
    [ -d "$1/backend/.venv" ] && [ -f "$1/frontend/web/dist/index.html" ]
}

resolve_app_dir() {
    if [ -n "${MNEMIFY_APP_DIR:-}" ]; then
        printf '%s\n' "$MNEMIFY_APP_DIR"
        return
    fi
    # skills/mnemify/scripts -> repo root, when the skill is used from a checkout
    _checkout=$(CDPATH='' cd -- "$SKILL_SCRIPTS/../../.." 2>/dev/null && pwd -P || true)
    if [ -n "$_checkout" ] && [ -f "$_checkout/backend/pyproject.toml" ] && is_set_up "$_checkout"; then
        printf '%s\n' "$_checkout"
        return
    fi
    # Already installed by hand? The launcher setup.sh created records where.
    # Reusing it keeps one copy of the app and leaves that launcher alone.
    _known=""
    if [ -f "$HOME/Applications/Mnemify.app/Contents/Resources/mnemify-repo" ]; then
        _known=$(cat "$HOME/Applications/Mnemify.app/Contents/Resources/mnemify-repo" 2>/dev/null || true)
    elif [ -f "${XDG_DATA_HOME:-$HOME/.local/share}/applications/mnemify.desktop" ]; then
        _known=$(sed -n 's/^Path=//p' "${XDG_DATA_HOME:-$HOME/.local/share}/applications/mnemify.desktop" | head -n 1)
    fi
    if [ -n "$_known" ] && is_set_up "$_known"; then
        printf '%s\n' "$_known"
        return
    fi
    printf '%s\n' "$HOME/.mnemify/app"
}

APP=$(resolve_app_dir)

fetch() {
    # fetch URL [OUTFILE] — to stdout without OUTFILE
    if command -v curl >/dev/null 2>&1; then
        if [ $# -eq 2 ]; then curl -fsSL "$1" -o "$2"; else curl -fsSL "$1"; fi
    elif command -v wget >/dev/null 2>&1; then
        if [ $# -eq 2 ]; then wget -q "$1" -O "$2"; else wget -q "$1" -O -; fi
    else
        printf 'Need curl or wget to download Mnemify.\n' >&2
        return 1
    fi
}

extract_zip() {
    # extract_zip ZIP DESTDIR
    if command -v unzip >/dev/null 2>&1; then
        unzip -q "$1" -d "$2"
    elif command -v bsdtar >/dev/null 2>&1; then
        bsdtar -xf "$1" -C "$2"
    elif command -v python3 >/dev/null 2>&1; then
        python3 -m zipfile -e "$1" "$2"
    else
        printf 'Need unzip (or bsdtar, or python3) to unpack the download.\n' >&2
        return 1
    fi
}

do_install() {
    _update=0
    for _a in "$@"; do
        case "$_a" in
            --update) _update=1 ;;
            *) printf 'Unknown option: %s\n' "$_a" >&2; exit 2 ;;
        esac
    done

    if [ "$_update" -eq 0 ] && is_set_up "$APP"; then
        printf 'Mnemify is already installed in %s\n' "$APP"
        return 0
    fi

    _start=$(date +%s)
    if [ -d "$APP/.git" ]; then
        # A git checkout: never unzip a release over someone's working tree.
        printf 'Setting up the checkout in %s\n' "$APP"
    else
        printf 'Finding the latest Mnemify release...\n'
        _url=$(fetch "https://api.github.com/repos/$REPO_SLUG/releases/latest" \
            | grep -o '"browser_download_url"[^"]*"[^"]*mnemify-v[^"]*\.zip"' \
            | head -n 1 | sed 's/.*"\(https[^"]*\)"$/\1/')
        if [ -z "$_url" ]; then
            printf 'Could not find a release ZIP for %s (GitHub rate limit, or no network?).\n' "$REPO_SLUG" >&2
            printf 'Download one from https://github.com/%s/releases/latest, unzip it, and set MNEMIFY_APP_DIR to that folder.\n' "$REPO_SLUG" >&2
            exit 1
        fi
        _tmp=$(mktemp -d)
        trap 'rm -rf "$_tmp"' EXIT
        printf 'Downloading %s\n' "$_url"
        fetch "$_url" "$_tmp/mnemify.zip"
        mkdir "$_tmp/x"
        extract_zip "$_tmp/mnemify.zip" "$_tmp/x"
        _src=$(find "$_tmp/x" -mindepth 1 -maxdepth 1 -type d | head -n 1)
        if [ -z "$_src" ] || [ ! -f "$_src/setup.sh" ]; then
            printf 'The download does not look like a Mnemify release.\n' >&2
            exit 1
        fi
        mkdir -p "$APP"
        # Copy over the folder: the documented update path. The app folder
        # holds code only, so nothing of the user's is overwritten.
        cp -R "$_src/." "$APP/"
    fi

    MNEMIFY_NONINTERACTIVE=1 MNEMIFY_DESKTOP_SHORTCUT=0 sh "$APP/setup.sh" --no-launch
    printf '\nMnemify installed in %s (%ss)\n' "$APP" "$(( $(date +%s) - _start ))"
}

do_connect() {
    if ! is_set_up "$APP"; then
        printf 'Mnemify is not installed yet. Run: sh %s/mnemify.sh install\n' "$SKILL_SCRIPTS" >&2
        exit 1
    fi
    if [ ! -x "$APP/backend/.venv/bin/mnemify" ]; then
        printf 'This install has no `mnemify` command. Run: sh %s/mnemify.sh install --update\n' "$SKILL_SCRIPTS" >&2
        exit 1
    fi
    if ! "$APP/backend/.venv/bin/mnemify" connect-agent --help >/dev/null 2>&1; then
        printf 'This Mnemify version has no MCP server yet. Run: sh %s/mnemify.sh install --update\n' "$SKILL_SCRIPTS" >&2
        exit 1
    fi
    "$APP/backend/.venv/bin/mnemify" connect-agent "$@"
}

cmd=${1:-}
[ $# -gt 0 ] && shift

case "$cmd" in
    install)
        _root_installer=$(CDPATH='' cd -- "$SKILL_SCRIPTS/../../.." 2>/dev/null && pwd -P || true)
        if [ -n "$_root_installer" ] && [ -f "$_root_installer/install.sh" ]; then
            MNEMIFY_APP_DIR="$APP" sh "$_root_installer/install.sh" --no-launch "$@"
        else
            do_install "$@"
            printf '\n'
            do_connect
        fi
        ;;
    connect)
        do_connect "$@"
        ;;
    *)
        sed -n '2,10p' "$0" | sed 's/^# \{0,1\}//'
        exit 2
        ;;
esac
