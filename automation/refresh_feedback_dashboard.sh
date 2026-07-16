#!/usr/bin/env bash
# Refresh the Marketing Funnel dashboard (analytics/feedback) and deploy it.
#
#   1. Pull fresh outcome snapshots (GA4, GSC, X, Ahrefs, Profound GEO)
#   2. Rebuild state.json (also pulls HubSpot + gates + asset inventory live)
#   3. Render dashboard.html
#   4. Copy it into the cloudflare-containers-vibes container + commit/push
#      Cloudflare auto-deploys marketing-funnel.allium.run on push (Allium SSO-gated).
#
# Run manually:  bash automation/refresh_feedback_dashboard.sh
# Runs daily via launchd (see setup_feedback_cron.sh).
#
# Each adapter is error-tolerant: a single source failing (e.g. Ahrefs key absent)
# logs a warning and the build falls back to that source's last snapshot.
set -uo pipefail

MARKETING="$HOME/Documents/marketing"
# .venv first: system python3 is 3.9 and can't parse the `str | None` hints in config.py.
# uv (for the GA4/GSC adapters with inline deps) lives in ~/.local/bin.
export PATH="$MARKETING/.venv/bin:$HOME/.local/bin:/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin"
PY="$MARKETING/.venv/bin/python3"
[ -x "$PY" ] || PY="python3"   # fallback; refresh will warn loudly if this is <3.10

FEEDBACK="$MARKETING/analytics/feedback"
SRC="$FEEDBACK/dashboard.html"
CONTAINER_REPO="$HOME/cloudflare-containers-vibes"
CONTAINER_HTML="$CONTAINER_REPO/containers/marketing-funnel/index.html"

log() { echo "[$(date '+%Y-%m-%d %H:%M:%S')] $*"; }

cd "$FEEDBACK"

# 1. Pull fresh snapshots (order-independent; build_state reads latest of each)
log "Pulling outcome snapshots…"
run_adapter() {  # name, command...
  local name="$1"; shift
  if "$@" >/dev/null 2>&1; then log "  ok   $name"; else log "  WARN $name failed — using last snapshot"; fi
}
run_adapter "ga4  (uv)"        uv run outcomes_ga4.py
run_adapter "gsc  (uv)"        uv run outcomes_gsc.py
run_adapter "x impressions"    "$PY" outcomes_x_impressions.py
run_adapter "ahrefs ranks"     "$PY" rank_tracker.py
run_adapter "profound geo"     "$PY" outcomes_profound.py

# 2. + 3. Rebuild state + render (build_state pulls HubSpot/gates/inventory itself)
log "Building state.json…"
"$PY" build_state.py
log "Rendering dashboard.html…"
"$PY" render_dashboard.py

# 4. Deploy: copy into container, commit + push (rebase first — repo auto-syncs)
cp "$SRC" "$CONTAINER_HTML"
cd "$CONTAINER_REPO"
git pull --rebase --autostash origin main
if git diff --quiet -- "$CONTAINER_HTML"; then
  log "No dashboard change — nothing to deploy."
  exit 0
fi
git add "$CONTAINER_HTML"
git commit -m "Refresh marketing funnel dashboard ($(date '+%Y-%m-%d'))"
git push origin main
log "Deployed. Cloudflare will rebuild marketing-funnel.allium.run (~3 min)."
