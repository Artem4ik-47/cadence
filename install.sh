#!/bin/sh
# Install Cadence for the current user: launcher command, menu entry and icon.
# It runs straight from this checkout, so `git pull` updates the installed app.
# Usage: ./install.sh [--desktop]   (--desktop also puts a shortcut on ~/Desktop)
set -eu

REPO=$(cd "$(dirname "$0")" && pwd)
APP_ID=io.github.cadence.Player
BIN=${XDG_BIN_HOME:-$HOME/.local/bin}
DATA=${XDG_DATA_HOME:-$HOME/.local/share}

mkdir -p "$BIN" "$DATA/applications" "$DATA/icons/hicolor/scalable/apps"

rm -f "$BIN/cadence"  # may be a stale symlink; never write through it
cat > "$BIN/cadence" <<SH
#!/bin/sh
exec env PYTHONPATH="$REPO\${PYTHONPATH:+:\$PYTHONPATH}" python3 -m cadence "\$@"
SH
chmod 755 "$BIN/cadence"

# Absolute Exec so the entry works even if ~/.local/bin isn't on the session PATH.
rm -f "$DATA/applications/$APP_ID.desktop"
sed "s|^Exec=cadence|Exec=$BIN/cadence|" "$REPO/data/$APP_ID.desktop" \
  > "$DATA/applications/$APP_ID.desktop"
chmod 644 "$DATA/applications/$APP_ID.desktop"

rm -f "$DATA/icons/hicolor/scalable/apps/$APP_ID.svg"
cp "$REPO/data/$APP_ID.svg" "$DATA/icons/hicolor/scalable/apps/$APP_ID.svg"

if [ "${1:-}" = "--desktop" ]; then
  DESK=$(xdg-user-dir DESKTOP 2>/dev/null || echo "$HOME/Desktop")
  mkdir -p "$DESK"
  cp "$DATA/applications/$APP_ID.desktop" "$DESK/$APP_ID.desktop"
  chmod 755 "$DESK/$APP_ID.desktop"
  command -v gio >/dev/null && gio set "$DESK/$APP_ID.desktop" metadata::trusted true || true
fi

command -v update-desktop-database >/dev/null && update-desktop-database "$DATA/applications" || true
command -v gtk-update-icon-cache >/dev/null && gtk-update-icon-cache -q -t "$DATA/icons/hicolor" || true

echo "Installed: $BIN/cadence, menu entry and icon under $DATA"
