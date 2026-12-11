#!/usr/bin/env bash

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
ENV_TEMPLATE="$SCRIPT_DIR/hermes-env.example"
REQUIRED_KEYS=(
    API_SERVER_KEY
    HERMES_DASHBOARD_BASIC_AUTH_USERNAME
    HERMES_DASHBOARD_BASIC_AUTH_PASSWORD
    HERMES_DASHBOARD_BASIC_AUTH_SECRET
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
KNOWN_PUBLIC_CREDENTIAL_VALUES=(
    admin
    hermes
    3f0d6858ecbec71417f5907d78d2f6c2618e7f57d89c4ebc6e6a71efeb5bc5cb
    28765d337208aa3c0b6671cb1969e8cad9c22d7b7967b216
    28765d337208aa3c0b6671cb1969e8cad9c22d7b7967b21628765d337208aa3c
    'scrypt$16384$8$1$QJMs7wfRIelUP6tXKnzgTg==$d4nrKch8xCpKe5pV5hGK5S+CnJrLLF8idO56e58Tlhw='
)

ROTATE=0
DATA_DIR="$REPO_DIR/data"
while [ "$#" -gt 0 ]; do
    case "$1" in
        --rotate)
            ROTATE=1
            ;;
        --data-dir)
            [ "$#" -ge 2 ] || {
                echo "Usage: bash docker/generate-secrets.sh [--data-dir PATH] [--rotate]" >&2
                exit 2
            }
            DATA_DIR="$2"
            shift
            ;;
        *)
            echo "Usage: bash docker/generate-secrets.sh [--data-dir PATH] [--rotate]" >&2
            exit 2
            ;;
    esac
    shift
done
if command -v cygpath >/dev/null 2>&1 &&
    [[ "$DATA_DIR" =~ ^[[:alpha:]]:[/\\] ]]; then
    DATA_DIR="$(cygpath -u "$DATA_DIR")"
elif [[ "$DATA_DIR" != /* ]]; then
    DATA_DIR="$REPO_DIR/$DATA_DIR"
fi
ENV_FILE="$DATA_DIR/.env"

log() {
    printf '[secrets] %s\n' "$*"
}

die() {
    printf '[secrets] ERROR: %s\n' "$*" >&2
    exit 1
}

random_hex() {
    local byte_count="$1"
    local value

    if command -v openssl >/dev/null 2>&1; then
        value="$(openssl rand -hex "$byte_count")"
    elif command -v od >/dev/null 2>&1 && [ -r /dev/urandom ]; then
        value="$(od -An -N"$byte_count" -tx1 /dev/urandom | tr -d '[:space:]')"
    else
        die "openssl or /dev/urandom with od is required to generate credentials"
    fi
    [ "${#value}" -eq "$((byte_count * 2))" ] ||
        die "credential generator returned an invalid value"
    printf '%s' "$value"
}

read_env_value() {
    local key="$1"

    awk -v wanted="$key" '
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
            if (length(name) >= 2 && substr(name, 1, 1) == "\047" &&
                    substr(name, length(name), 1) == "\047") {
                name = substr(name, 2, length(name) - 2)
            }
            if (name == wanted) {
                value = substr(line, separator + 1)
            }
        }
        END { printf "%s", value }
    ' "$ENV_FILE"
}

read_env_assignment_line() {
    local key="$1"

    awk -v wanted="$key" '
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
            if (length(name) >= 2 && substr(name, 1, 1) == "\047" &&
                    substr(name, length(name), 1) == "\047") {
                name = substr(name, 2, length(name) - 2)
            }
            if (name == wanted) {
                original = $0
                sub(/\r$/, "", original)
            }
        }
        END { printf "%s", original }
    ' "$ENV_FILE"
}

env_value_count() {
    local key="$1"

    awk -v wanted="$key" '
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
            if (length(name) >= 2 && substr(name, 1, 1) == "\047" &&
                    substr(name, length(name), 1) == "\047") {
                name = substr(name, 2, length(name) - 2)
            }
            if (name == wanted) {
                count++
            }
        }
        END { printf "%d", count }
    ' "$ENV_FILE"
}

credential_is_usable() {
    local key="$1"
    local value="$2"
    local known
    local suffix

    [ "$(env_value_count "$key")" -eq 1 ] || return 1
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
        if [ "$value" = "$known" ]; then
            return 1
        fi
    done
    return 0
}

policy_is_secure() {
    local key="$1"
    local expected="$2"

    [ "$(env_value_count "$key")" -eq 1 ] || return 1
    awk -v wanted="$key" -v expected="$expected" '
        function env_name(line, separator, name) {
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
            if (length(name) >= 2 && substr(name, 1, 1) == "\047" &&
                    substr(name, length(name), 1) == "\047") {
                name = substr(name, 2, length(name) - 2)
            }
            return name
        }
        {
            line = $0
            original = line
            sub(/\r$/, "", original)
            if (env_name(line) == wanted) {
                separator = index(line, "=")
                value = substr(line, separator + 1)
                count++
                if (original != wanted "=" expected || value != expected) {
                    insecure = 1
                }
            }
        }
        END { exit !(count == 1 && !insecure) }
    ' "$ENV_FILE"
}

generate_value() {
    case "$1" in
        API_SERVER_KEY|HERMES_DASHBOARD_BASIC_AUTH_PASSWORD|HERMES_DASHBOARD_BASIC_AUTH_SECRET)
            random_hex 32
            ;;
        HERMES_DASHBOARD_BASIC_AUTH_USERNAME)
            printf 'hermes-%s' "$(random_hex 8)"
            ;;
        *)
            die "unknown owned credential: $1"
            ;;
    esac
}

env_has_multiline_statement() {
    awk '
        {
            line = $0
            sub(/\r$/, "", line)
            sub(/^\xef\xbb\xbf/, "", line)
            sub(/^[[:space:]]*/, "", line)
            if (line == "" || substr(line, 1, 1) == "#") {
                next
            }
            if (line ~ /^export[[:space:]]+/) {
                sub(/^export[[:space:]]+/, "", line)
            }
            separator = index(line, "=")
            if (!separator) {
                next
            }
            value = substr(line, separator + 1)
            sub(/^[[:space:]]*/, "", value)
            quote = substr(value, 1, 1)
            if (quote != "\047" && quote != "\"") {
                next
            }
            closed = 0
            for (position = 2; position <= length(value); position++) {
                character = substr(value, position, 1)
                if (character == "\\") {
                    position++
                } else if (character == quote) {
                    closed = 1
                    break
                }
            }
            if (!closed) {
                multiline = 1
                exit
            }
        }
        END { exit multiline ? 1 : 0 }
    ' "$ENV_FILE"
}

umask 077
if [ -L "$DATA_DIR" ]; then
    die "refusing symlinked data directory: $DATA_DIR"
fi
mkdir -p "$DATA_DIR"
chmod 700 "$DATA_DIR"

if [ -L "$ENV_FILE" ]; then
    die "refusing symlinked credential file: $ENV_FILE"
fi
if [ ! -f "$ENV_FILE" ]; then
    [ -f "$ENV_TEMPLATE" ] || die "missing credential template: $ENV_TEMPLATE"
    cp "$ENV_TEMPLATE" "$ENV_FILE"
    log "Created $ENV_FILE from docker/hermes-env.example"
fi
chmod 600 "$ENV_FILE"
if ! env_has_multiline_statement; then
    die "ambiguous multiline dotenv statement; edit $ENV_FILE before generating credentials"
fi

VALUES=()
NEEDS_UPDATE=0
for index in "${!REQUIRED_KEYS[@]}"; do
    key="${REQUIRED_KEYS[$index]}"
    existing="$(read_env_value "$key")"
    if [ "$ROTATE" -eq 0 ] &&
        credential_is_usable "$key" "$existing"; then
        VALUES["$index"]="$existing"
    else
        VALUES["$index"]="$(generate_value "$key")"
        NEEDS_UPDATE=1
    fi
done
for index in "${!POLICY_KEYS[@]}"; do
    if ! policy_is_secure "${POLICY_KEYS[$index]}" "${POLICY_VALUES[$index]}"; then
        NEEDS_UPDATE=1
    fi
done

if [ "$NEEDS_UPDATE" -eq 0 ]; then
    log "Required credentials already exist; nothing was changed"
    exit 0
fi

TEMP_FILE="$(mktemp "$DATA_DIR/.env.generated.XXXXXX")"
trap 'rm -f "$TEMP_FILE"' EXIT
chmod 600 "$TEMP_FILE"

awk '
    function env_name(line, separator, name) {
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
        if (length(name) >= 2 && substr(name, 1, 1) == "\047" &&
                substr(name, length(name), 1) == "\047") {
            name = substr(name, 2, length(name) - 2)
        }
        return name
    }
    {
        name = env_name($0)
        if (name != "API_SERVER_KEY" &&
            name != "HERMES_DASHBOARD_BASIC_AUTH_USERNAME" &&
            name != "HERMES_DASHBOARD_BASIC_AUTH_PASSWORD" &&
            name != "HERMES_DASHBOARD_BASIC_AUTH_SECRET" &&
            name != "WEIXIN_ALLOW_ALL_USERS" &&
            name != "GATEWAY_ALLOW_ALL_USERS" &&
            name != "WEIXIN_DM_POLICY" &&
            name != "WEIXIN_GROUP_POLICY" &&
            name != "WEIXIN_BASE_URL") {
            print
        }
    }
' "$ENV_FILE" > "$TEMP_FILE"

for index in "${!REQUIRED_KEYS[@]}"; do
    printf '%s=%s\n' "${REQUIRED_KEYS[$index]}" "${VALUES[$index]}" >> "$TEMP_FILE"
done
for index in "${!POLICY_KEYS[@]}"; do
    printf '%s=%s\n' "${POLICY_KEYS[$index]}" "${POLICY_VALUES[$index]}" >> "$TEMP_FILE"
done

if cmp -s "$TEMP_FILE" "$ENV_FILE"; then
    rm -f "$TEMP_FILE"
    trap - EXIT
else
    mv -f "$TEMP_FILE" "$ENV_FILE"
    trap - EXIT
fi
chmod 600 "$ENV_FILE"

if [ "$ROTATE" -eq 1 ]; then
    log "Rotated required API and dashboard credentials"
else
    log "Updated required credentials and secure deployment policy"
fi
