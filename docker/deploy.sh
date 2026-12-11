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
#   3. Validates and migrates persisted deployment security state
#   4. Recreates the stack from the fork's GHCR-published image with:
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
KNOWN_PUBLIC_CREDENTIAL_VALUES=(
    admin
    hermes
    3f0d6858ecbec71417f5907d78d2f6c2618e7f57d89c4ebc6e6a71efeb5bc5cb
    28765d337208aa3c0b6671cb1969e8cad9c22d7b7967b216
    28765d337208aa3c0b6671cb1969e8cad9c22d7b7967b21628765d337208aa3c
    'scrypt$16384$8$1$QJMs7wfRIelUP6tXKnzgTg==$d4nrKch8xCpKe5pV5hGK5S+CnJrLLF8idO56e58Tlhw='
)
POLICY_KEYS=(
    WEIXIN_ALLOW_ALL_USERS
    GATEWAY_ALLOW_ALL_USERS
    WEIXIN_DM_POLICY
    WEIXIN_GROUP_POLICY
    WEIXIN_BASE_URL
)
POLICY_VALUES=(
    0
    false
    disabled
    disabled
    https://ilinkai.weixin.qq.com
)

log()  { echo -e "${CYAN}[hermes]${NC} $*"; }
ok()   { echo -e "${GREEN}[hermes]${NC} $*"; }
warn() { echo -e "${YELLOW}[hermes]${NC} $*"; }
die()  { echo -e "${RED}[hermes] ERROR:${NC} $*" >&2; exit 1; }

read_env_value() {
    awk -v wanted="$1" '
        {
            line = $0
            sub(/\r$/, "", line)
            sub(/^\xef\xbb\xbf/, "", line)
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

read_env_assignment_line() {
    awk -v wanted="$1" '
        {
            line = $0
            sub(/\r$/, "", line)
            sub(/^\xef\xbb\xbf/, "", line)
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
                original = $0
                sub(/\r$/, "", original)
            }
        }
        END { printf "%s", original }
    ' data/.env
}

env_declaration_count() {
    awk -v wanted="$1" '
        {
            line = $0
            sub(/\r$/, "", line)
            sub(/^\xef\xbb\xbf/, "", line)
            sub(/^[[:space:]]*/, "", line)
            if (line ~ /^export[[:space:]]+/) {
                sub(/^export[[:space:]]+/, "", line)
            }
            separator = index(line, "=")
            if (separator) {
                name = substr(line, 1, separator - 1)
            } else {
                name = line
                sub(/[[:space:]]+#.*$/, "", name)
            }
            gsub(/[[:space:]]+$/, "", name)
            if (name == wanted) {
                count++
            }
        }
        END { printf "%d", count }
    ' data/.env
}

credential_is_safe() {
    local key="$1"
    local value="$2"
    local known
    local suffix

    [ "$(env_declaration_count "$key")" -eq 1 ] || return 1
    [ "$(read_env_assignment_line "$key")" = "$key=$value" ] || return 1
    case "$key" in
        HERMES_DASHBOARD_BASIC_AUTH_USERNAME)
            case "$value" in
                hermes-*) ;;
                *) return 1 ;;
            esac
            suffix="${value#hermes-}"
            [ "${#suffix}" -eq 16 ] || return 1
            case "$suffix" in
                *[!0-9a-f]*) return 1 ;;
            esac
            ;;
        API_SERVER_KEY|HERMES_DASHBOARD_BASIC_AUTH_PASSWORD|HERMES_DASHBOARD_BASIC_AUTH_SECRET)
            [ "${#value}" -eq 64 ] || return 1
            case "$value" in
                *[!0-9a-f]*) return 1 ;;
            esac
            ;;
        *)
            return 1
            ;;
    esac
    for known in "${KNOWN_PUBLIC_CREDENTIAL_VALUES[@]}"; do
        [ "$value" = "$known" ] && return 1
    done
    return 0
}

policy_is_canonical() {
    local key="$1"
    local expected="$2"
    local value

    [ "$(env_declaration_count "$key")" -eq 1 ] || return 1
    value="$(read_env_value "$key")"
    [ "$(read_env_assignment_line "$key")" = "$key=$expected" ] || return 1
    [ "$value" = "$expected" ]
}

assert_secure_deployment_env() {
    local key
    local index

    for key in \
        API_SERVER_KEY \
        HERMES_DASHBOARD_BASIC_AUTH_USERNAME \
        HERMES_DASHBOARD_BASIC_AUTH_PASSWORD \
        HERMES_DASHBOARD_BASIC_AUTH_SECRET; do
        if ! credential_is_safe "$key" "$(read_env_value "$key")"; then
            die "required credential ${key} is missing, duplicated, or noncanonical in data/.env"
        fi
    done
    for index in "${!POLICY_KEYS[@]}"; do
        if ! policy_is_canonical "${POLICY_KEYS[$index]}" "${POLICY_VALUES[$index]}"; then
            die "deployment policy ${POLICY_KEYS[$index]} is missing, duplicated, or noncanonical in data/.env"
        fi
    done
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

assert_secure_deployment_env

# ── Migrate persisted deployment security state ──────────────────────────────
MIGRATION_SCRIPT="$(pwd -P)/docker/migrate-deployment-security.py"
if command -v cygpath >/dev/null 2>&1; then
    MIGRATION_SCRIPT="$(cygpath -m "$MIGRATION_SCRIPT")"
fi
[ -f "$MIGRATION_SCRIPT" ] ||
    die "missing persisted-state migration script: docker/migrate-deployment-security.py"
log "Validating and migrating persisted deployment security state ..."
HERMES_FORK_IMAGE= docker compose -f docker-compose.upstream.yml run --rm --no-deps --no-TTY \
    --entrypoint "" \
    --volume "$MIGRATION_SCRIPT:/opt/migrate-deployment-security.py:ro" \
    hermes-gateway python3 /opt/migrate-deployment-security.py --data-dir /opt/data
assert_secure_deployment_env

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
