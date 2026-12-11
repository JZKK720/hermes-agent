#!/usr/bin/env bash
# docker/deploy.sh — One-liner installer for the JZKK720/hermes-agent fork
#
# Usage (fresh machine):
#   curl -fsSL https://raw.githubusercontent.com/JZKK720/hermes-agent/main/docker/deploy.sh | bash
#
# Or clone first, then run:
#   bash docker/deploy.sh
#
# Prerequisites:
#   - Docker + Docker Compose v2 (https://docs.docker.com/get-docker/)
#   - Ollama running on host port 11434 with the target model pulled:
#       ollama pull nemotron-3.5-lightning:30b-a3b
#
# What this script does:
#   1. Clones JZKK720/hermes-agent (skipped if already cloned)
#   2. Generates required API/dashboard credentials in the gitignored data/.env
#   3. Recreates the stack from the fork's GHCR-published image with:
#      docker compose -f docker-compose.upstream.yml up -d --pull always --force-recreate --remove-orphans
# ============================================================================

set -euo pipefail

REPO_URL="https://github.com/JZKK720/hermes-agent.git"
REPO_DIR="hermes-agent"

GREEN='\033[0;32m'
CYAN='\033[0;36m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
NC='\033[0m'

log()  { echo -e "${CYAN}[hermes]${NC} $*"; }
ok()   { echo -e "${GREEN}[hermes]${NC} $*"; }
warn() { echo -e "${YELLOW}[hermes]${NC} $*"; }
die()  { echo -e "${RED}[hermes] ERROR:${NC} $*" >&2; exit 1; }

read_env_value() {
    awk -v wanted="$1" '
        {
            line = $0
            sub(/\r$/, "", line)
            sub(/^[[:space:]]*/, "", line)
            if (line ~ /^export[[:space:]]+/) {
                sub(/^export[[:space:]]+/, "", line)
            }
            separator = index(line, "=")
            if (!separator) {
                next
            }
            name = substr(line, 1, separator - 1)
            gsub(/[[:space:]]+$/, "", name)
            if (name == wanted) {
                value = substr(line, separator + 1)
            }
        }
        END { printf "%s", value }
    ' data/.env
}

value_is_set() {
    case "$1" in
        ""|'""'|"''") return 1 ;;
        *[![:space:]]*) return 0 ;;
        *) return 1 ;;
    esac
}

# ── Preflight checks ──────────────────────────────────────────────────────────
command -v docker  >/dev/null 2>&1 || die "docker not found. Install from https://docs.docker.com/get-docker/"
docker compose version >/dev/null 2>&1 || die "docker compose (v2) not found. Upgrade Docker Desktop or install the plugin."

# ── Confirm Ollama is reachable ───────────────────────────────────────────────
if curl -sf http://localhost:11434/api/tags >/dev/null 2>&1; then
    ok "Ollama is running on :11434"
else
    warn "Ollama not detected on :11434 — containers will start but model calls will fail."
    warn "Start Ollama and run: ollama pull nemotron-3.5-lightning:30b-a3b"
fi

# ── Clone (if not already inside the repo) ───────────────────────────────────
if [ ! -f "docker-compose.yml" ]; then
    log "Cloning ${REPO_URL} ..."
    git clone "$REPO_URL" "$REPO_DIR"
    cd "$REPO_DIR"
else
    log "Already inside hermes-agent repo — skipping clone."
fi

# ── Generate required local credentials ───────────────────────────────────────
bash docker/generate-secrets.sh

for key in \
    API_SERVER_KEY \
    HERMES_DASHBOARD_BASIC_AUTH_USERNAME \
    HERMES_DASHBOARD_BASIC_AUTH_PASSWORD \
    HERMES_DASHBOARD_BASIC_AUTH_SECRET; do
    if ! value_is_set "$(read_env_value "$key")"; then
        die "required credential ${key} is missing from data/.env"
    fi
done

# ── Migrate persisted deployment security policy ──────────────────────────────
if [ -f "data/config.yaml" ]; then
    log "Migrating persisted security policy in data/config.yaml ..."
    docker compose -f docker-compose.upstream.yml run --rm --no-deps --no-TTY \
        --entrypoint "" hermes-gateway python3 -c '
import os
from pathlib import Path

import yaml

path = Path("/opt/data/config.yaml")
with path.open(encoding="utf-8") as stream:
    loaded = yaml.safe_load(stream)
if loaded is None:
    cfg = {}
elif isinstance(loaded, dict):
    cfg = loaded
else:
    raise TypeError("data/config.yaml must contain a mapping")

changed = False

def required_mapping(parent, key, label):
    global changed
    if key not in parent:
        parent[key] = {}
        changed = True
    value = parent[key]
    if not isinstance(value, dict):
        raise TypeError(f"{label} must contain a mapping")
    return value

platforms = required_mapping(cfg, "platforms", "platforms")
weixin = required_mapping(platforms, "weixin", "platforms.weixin")
extra = required_mapping(weixin, "extra", "platforms.weixin.extra")
desired_extra = {
    "dm_policy": "disabled",
    "group_policy": "disabled",
    "base_url": "https://ilinkai.weixin.qq.com",
}
for key, value in desired_extra.items():
    if extra.get(key) != value:
        extra[key] = value
        changed = True

if "dashboard" in cfg:
    dashboard = cfg["dashboard"]
    if not isinstance(dashboard, dict):
        raise TypeError("dashboard must contain a mapping")
    if "basic_auth" in dashboard:
        basic_auth = dashboard["basic_auth"]
        if not isinstance(basic_auth, dict):
            raise TypeError("dashboard.basic_auth must contain a mapping")
        for key in ("username", "password", "password_hash", "secret"):
            if key in basic_auth:
                del basic_auth[key]
                changed = True
        if not basic_auth:
            del dashboard["basic_auth"]
            changed = True

if changed:
    temporary = path.with_name(f".{path.name}.migrating")
    try:
        with temporary.open("w", encoding="utf-8") as stream:
            yaml.safe_dump(cfg, stream, sort_keys=False, allow_unicode=True)
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()
    print("persisted config migrated")
else:
    print("persisted config already secure")
'
fi

# ── Pull + recreate ───────────────────────────────────────────────────────────
log "Refreshing the fork's GHCR-published Hermes image and recreating services..."
docker compose -f docker-compose.upstream.yml up -d --pull always --force-recreate --remove-orphans

echo ""
ok "Hermes-Agent is up!"
echo ""
echo -e "  ${CYAN}Web UI${NC}              : http://localhost:9119"
echo -e "  ${CYAN}WeChat gateway${NC}      : hermes-gateway (outbound only, no host port)"
echo -e "  ${CYAN}PostgreSQL${NC}          : localhost:5433"
echo ""
echo -e "  ${CYAN}Interactive CLI${NC}     : docker exec -it hermes-web hermes"
echo -e "  ${CYAN}Connect WeChat${NC}      : docker compose -f docker-compose.upstream.yml run --rm hermes-gateway hermes gateway setup  (then pick item 13: Weixin / WeChat)"
echo -e "  ${CYAN}View logs${NC}           : docker compose -f docker-compose.upstream.yml logs -f"
echo -e "  ${CYAN}Stop all${NC}            : docker compose -f docker-compose.upstream.yml down"
echo ""
warn "Config lives in data/config.yaml — edit the model name or settings there."
warn "Default model: nemotron-3.5-lightning:30b-a3b — change it in data/config.yaml"
warn "Vision model: qwen3.8:27b (for image analysis) — pull it with: ollama pull qwen3.8:27b"
warn "Ollama is reached at http://host.docker.internal:11434 — make sure it is running on the host."
