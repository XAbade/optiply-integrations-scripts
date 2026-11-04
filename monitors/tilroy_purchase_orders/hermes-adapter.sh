#!/bin/sh
# Reference adapter for a Hermes `no_agent` cron job (stdout -> Slack).
# Hermes delivers stdout only on exit 0 and turns non-zero exits into a bounded error
# notification, so this always hands the full report over and exits 0 whenever the monitor
# produced one; scheduler success means "report delivered", not "tenant healthy".
# The monitor's own exit code (0 healthy / 1 mismatch / 2 incomplete) is kept in the retained JSON.
set -u

ROOT="${OPTIPLY_SCRIPTS_ROOT:-/Users/optiply/Dev/optiply/ETLs/optiply-scripts}"
PYTHON="${MONITOR_PYTHON:-/opt/homebrew/bin/python3}"
OUT_DIR="${MONITOR_OUT_DIR:-$HOME/.local/share/optiply/monitors}"
TITLE='Monitor Bos&Receipts Tilroy | TwiceAsNice-1384'

mkdir -p "$OUT_DIR"
stamp=$(date -u +%Y%m%dT%H%M%SZ)
base="$OUT_DIR/tilroy-1384-$stamp"

report=$("$PYTHON" "$ROOT/monitors/tilroy_purchase_orders/monitor.py" \
  --tenant 1384 --coupling 1651 --title "$TITLE" --json-out "$base.json" 2>"$base.err")
rc=$?
printf '%s\n' "$report" >"$base.txt"

case "$report" in
  "$TITLE"*|"**$TITLE**"*)
    printf '%s\n' "$report"
    exit 0
    ;;
esac

# No report: alert with the title and fail the run so Hermes also raises its error notification.
printf '**%s**\n❌ **Monitor failed - coverage unknown** · %s\n> monitor exit %s, no report produced; see %s.err\n' "$TITLE" "$stamp" "$rc" "$base"
exit 1
