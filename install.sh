#!/bin/sh
# Mnemify — one-line installer and updater (macOS / Linux).
#
#   curl -fsSL https://raw.githubusercontent.com/mnemify-ai/mnemify/main/install.sh | sh
#   curl -fsSL https://raw.githubusercontent.com/mnemify-ai/mnemify/main/install.sh | sh -s -- --update
#
# Flags (also settable via MNEMIFY_UPDATE=1, MNEMIFY_NO_LAUNCH=1, MNEMIFY_NO_CONNECT=1):
#   --update       download the latest release over an existing install and re-run setup
#   --no-launch    install and connect MCP, but do not start the app afterwards
#   --no-connect   skip automatic `mnemify connect-agent` MCP registration
#
# Where the app goes: $MNEMIFY_APP_DIR, else an existing launcher's install
# folder, else ~/.mnemify/app. Your notes and compiled map live separately in
# your per-user data home (see README "Where your data lives").
#
# POSIX sh. No bashisms.

set -eu

REPO_SLUG="mnemify-ai/mnemify"

# uv installs into one of these; a fresh shell may not have them on PATH.
for _d in "$HOME/.local/bin" "$HOME/.cargo/bin" /opt/homebrew/bin /usr/local/bin; do
    if [ -d "$_d" ]; then
        case ":$PATH:" in
            *":$_d:"*) ;;
            *) PATH="$_d:$PATH" ;;
        esac
    fi
done
export PATH

UPDATE=${MNEMIFY_UPDATE:-0}
NO_LAUNCH=${MNEMIFY_NO_LAUNCH:-0}
NO_CONNECT=${MNEMIFY_NO_CONNECT:-0}

for _arg in "$@"; do
    case "$_arg" in
        --update) UPDATE=1 ;;
        --no-launch) NO_LAUNCH=1 ;;
        --no-connect) NO_CONNECT=1 ;;
        -h|--help)
            sed -n '2,15p' "$0" 2>/dev/null | sed 's/^# \{0,1\}//' || true
            exit 0
            ;;
        *)
            printf 'Unknown option: %s\n' "$_arg" >&2
            exit 2
            ;;
    esac
done

is_set_up() {
    [ -d "$1/backend/.venv" ] && [ -f "$1/frontend/web/dist/index.html" ]
}

resolve_app_dir() {
    if [ -n "${MNEMIFY_APP_DIR:-}" ]; then
        printf '%s\n' "$MNEMIFY_APP_DIR"
        return
    fi
    # Reuse an existing install registered by setup.sh's launcher.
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

fetch() {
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

install_cli_shim() {
    _bin="$1/backend/.venv/bin/mnemify"
    [ -x "$_bin" ] || return 0
    _dir="$HOME/.local/bin"
    if mkdir -p "$_dir" 2>/dev/null && [ -w "$_dir" ]; then
        _shim="$_dir/mnemify"
        cat > "$_shim" <<EOF
#!/bin/sh
exec "$_bin" "\$@"
EOF
        chmod +x "$_shim" 2>/dev/null || true
    fi
}

APP=$(resolve_app_dir)
START_TS=$(date +%s)

if [ "$UPDATE" -eq 0 ] && is_set_up "$APP"; then
    printf 'Mnemify is already installed in %s (pass --update to refresh).\n' "$APP"
else
    if [ -d "$APP/.git" ]; then
        # Never unzip a release over someone's git working tree.
        printf 'Setting up the git checkout in %s\n' "$APP"
    else
        printf 'Finding the latest Mnemify release...\n'
        _url=$(fetch "https://api.github.com/repos/$REPO_SLUG/releases/latest" \
            | grep -o '"browser_download_url"[^"]*"[^"]*mnemify-v[^"]*\.zip"' \
            | head -n 1 | sed 's/.*"\(https[^"]*\)"$/\1/')
        if [ -z "$_url" ]; then
            printf 'Could not find a release ZIP for %s (GitHub rate limit, or no network?).\n' "$REPO_SLUG" >&2
            printf 'Download one from https://github.com/%s/releases/latest, unzip it, and run: sh setup.sh\n' "$REPO_SLUG" >&2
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
        cp -R "$_src/." "$APP/"
    fi

    # Always non-interactive: this script is commonly piped into `sh`, where
    # stdin is the script itself rather than the user's terminal.
    MNEMIFY_NONINTERACTIVE=1 MNEMIFY_DESKTOP_SHORTCUT=0 sh "$APP/setup.sh" --no-launch
    printf '\nMnemify installed in %s (%ss)\n' "$APP" "$(( $(date +%s) - START_TS ))"
fi

install_cli_shim "$APP"

if [ "$NO_CONNECT" -eq 0 ]; then
    _mnemify="$APP/backend/.venv/bin/mnemify"
    if [ -x "$_mnemify" ]; then
        if "$_mnemify" connect-agent --help >/dev/null 2>&1; then
            printf '\nConnecting Mnemify MCP server to detected AI agents...\n'
            # Non-fatal when no supported agent is installed yet; connect-agent
            # still prints the manual stdio command for any MCP client.
            "$_mnemify" connect-agent || true
        else
            printf '\nNote: the downloaded Mnemify release does not include MCP (`connect-agent`) yet.\n'
            printf 'Re-run with --update once a release with MCP support is published.\n'
        fi
    fi
fi

if [ "$NO_LAUNCH" -eq 0 ]; then
    printf '\nStarting Mnemify in the background. Your browser will open in a moment.\n'
    nohup sh "$APP/mnemify.sh" --gui </dev/null >/dev/null 2>&1 &
fi
