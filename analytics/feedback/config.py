#!/usr/bin/env python3
"""
Feedback loop — central config + secret resolution.

Design rules (match the repo's existing conventions):
  - stdlib only (urllib), no MCP: this pipeline runs under launchd/cron where
    MCP servers are NOT available, so every data pull is direct HTTP.
  - No NEW secrets committed to git. Each secret is resolved at runtime:
      env var  ->  existing gitignored/known location  ->  local .secrets.json
    We read tokens out of the sibling automation scripts / ~/.allium/credentials
    that already hold them, rather than duplicating values.

Secrets resolved here:
  allium_key      ~/.allium/credentials (API_KEY=...)  | env ALLIUM_API_KEY
  anthropic_key   env ANTHROPIC_API_KEY
  hubspot_token   env HUBSPOT_API_TOKEN | automation/cio_to_hubspot_sync.py
  twitter_bearer  env TWITTER_BEARER    | automation/rodolf.py
  typefully_key   env TYPEFULLY_API_KEY | typefully_sync.py
  ghost_*         env GHOST_*           | typefully_sync.py
  profound_key    env PROFOUND_API_KEY  | .secrets.json  (may be absent -> GEO skipped)
  google token    gcloud ADC access token (GA4 + GSC; needs webmasters+analytics scopes)
"""

import os
import re
import json
import subprocess
import urllib.parse
from pathlib import Path

# ── Paths ─────────────────────────────────────────────────────────────────────

REPO_ROOT   = Path(__file__).resolve().parents[2]          # .../marketing
FEEDBACK_DIR = REPO_ROOT / "analytics" / "feedback"
CACHE_DIR    = FEEDBACK_DIR / "cache"
STATE_PATH   = FEEDBACK_DIR / "state.json"
SECRETS_PATH = FEEDBACK_DIR / ".secrets.json"              # gitignored, optional
KEYWORD_TARGETS_PATH = FEEDBACK_DIR / "keyword_targets.json"   # target keyword per generated article

AUTOMATION   = REPO_ROOT / "automation"
ALLIUM_CREDS = Path.home() / ".allium" / "credentials"

# ── Content source constants ──────────────────────────────────────────────────

ALLIUM_X_HANDLE          = "AlliumLabs"
TYPEFULLY_ALLIUM_X_SET   = 253766          # "AlliumLabs (X)"  (per typefully_sync.py)
TYPEFULLY_ALLIUM_LI_SET  = None            # TODO: Allium company LinkedIn set id (not yet identified)

GHOST_BASE_DEFAULT       = "https://allium.ghost.io/blog"

GA4_PROPERTY_ID          = "310883096"     # Allium Marketing property (confirmed w/ Alex Jul 2026)
GA4_SA_KEY               = str(Path.home() / ".config" / "gcloud" / "ga4-service-account.json")
GSC_SITE_URL             = "sc-domain:allium.so"   # domain property; adjust if URL-prefix property

HUBSPOT_PORTAL_ID        = "22678386"      # per research-report-gate/gate.py

# ── Benchmark windows (Jay's cluster decay test) ──────────────────────────────

BENCHMARK_WINDOWS = [7, 14, 28, 60, 90]    # days since publish

# ══════════════════════════════════════════════════════════════════════════════
# Secret resolution helpers
# ══════════════════════════════════════════════════════════════════════════════

def _local_secrets() -> dict:
    if SECRETS_PATH.exists():
        try:
            return json.loads(SECRETS_PATH.read_text())
        except Exception:
            return {}
    return {}


def _grep_const(path: Path, var: str) -> str | None:
    """Extract a Python string-literal constant from a script — the first quoted
    string after `VAR =` on that line (tolerates wrappers like unquote("..."))."""
    if not path.exists():
        return None
    m = re.search(rf'^{re.escape(var)}\s*=.*?["\']([^"\']+)["\']', path.read_text(), re.M)
    return m.group(1) if m else None


def allium_key() -> str | None:
    if os.environ.get("ALLIUM_API_KEY"):
        return os.environ["ALLIUM_API_KEY"]
    if ALLIUM_CREDS.exists():
        for line in ALLIUM_CREDS.read_text().splitlines():
            line = line.strip()
            if line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            if k.strip() == "API_KEY":
                return v.strip()
    return _local_secrets().get("allium_key")


def anthropic_key() -> str | None:
    return os.environ.get("ANTHROPIC_API_KEY") or _local_secrets().get("anthropic_key")


def hubspot_token() -> str | None:
    return (
        os.environ.get("HUBSPOT_API_TOKEN")
        or _grep_const(AUTOMATION / "cio_to_hubspot_sync.py", "HUBSPOT_TOKEN")
        or _grep_const(AUTOMATION / "cio_to_hubspot_sync.py", "HUBSPOT_API_TOKEN")
        or _local_secrets().get("hubspot_token")
    )


def twitter_bearer() -> str | None:
    raw = (
        os.environ.get("TWITTER_BEARER")
        or _grep_const(AUTOMATION / "rodolf.py", "TWITTER_BEARER")
        or _local_secrets().get("twitter_bearer")
    )
    # rodolf stores it URL-encoded and unquotes at use; normalize here.
    return urllib.parse.unquote(raw) if raw else None


def typefully_key() -> str | None:
    return (
        os.environ.get("TYPEFULLY_API_KEY")
        or _grep_const(REPO_ROOT / "typefully_sync.py", "TYPEFULLY_API_KEY")
        or _local_secrets().get("typefully_key")
    )


def ghost_creds() -> dict:
    sync = REPO_ROOT / "typefully_sync.py"
    return {
        "key_id": os.environ.get("GHOST_ADMIN_KEY_ID") or _grep_const(sync, "GHOST_ADMIN_KEY_ID"),
        "secret": os.environ.get("GHOST_ADMIN_SECRET") or _grep_const(sync, "GHOST_ADMIN_SECRET"),
        "base":   os.environ.get("GHOST_BASE_URL") or _grep_const(sync, "GHOST_BASE_URL") or GHOST_BASE_DEFAULT,
    }


def profound_key() -> str | None:
    return os.environ.get("PROFOUND_API_KEY") or _local_secrets().get("profound_key")


def ahrefs_key() -> str | None:
    return os.environ.get("AHREFS_API_KEY") or _local_secrets().get("ahrefs_key")


LINKEDIN_TOKEN_PATH = FEEDBACK_DIR / ".linkedin_token.json"
LINKEDIN_REDIRECT = "http://localhost:8080/callback"


def linkedin_creds() -> dict:
    ls = _local_secrets()
    return {"client_id": os.environ.get("LINKEDIN_CLIENT_ID") or ls.get("linkedin_client_id"),
            "client_secret": os.environ.get("LINKEDIN_CLIENT_SECRET") or ls.get("linkedin_client_secret")}


def x_oauth() -> dict:
    ls = _local_secrets()
    return {"api_key": ls.get("x_api_key"), "api_secret": ls.get("x_api_secret"),
            "access_token": ls.get("x_access_token"), "access_secret": ls.get("x_access_secret")}


def google_token() -> str | None:
    """ADC access token via gcloud. Requires the login to include
    analytics.readonly + webmasters.readonly scopes (see README unlock step)."""
    try:
        out = subprocess.run(
            ["gcloud", "auth", "application-default", "print-access-token"],
            capture_output=True, text=True, timeout=30,
        )
        return out.stdout.strip() or None
    except Exception:
        return None


# ── Availability report (used by build_state to skip gated adapters cleanly) ──

def availability() -> dict:
    return {
        "allium":    bool(allium_key()),
        "anthropic": bool(anthropic_key()),
        "hubspot":   bool(hubspot_token()),
        "twitter":   bool(twitter_bearer()),
        "typefully": bool(typefully_key()),
        "ghost":     bool(ghost_creds()["key_id"] and ghost_creds()["secret"]),
        "profound":  bool(profound_key()) or any((FEEDBACK_DIR / "imports" / "profound").glob("*.csv")),
        "google":    bool(google_token()),
    }


if __name__ == "__main__":
    avail = availability()
    print("Feedback loop — source availability:")
    for src, ok in avail.items():
        print(f"  {'OK ' if ok else '-- '} {src}")
    missing = [s for s, ok in avail.items() if not ok]
    if missing:
        print(f"\nGated / not yet wired: {', '.join(missing)}")
