#!/usr/bin/env python3
from __future__ import annotations

import argparse
import os
import re
import secrets
import stat
import sys
import tempfile
from collections.abc import MutableMapping
from io import StringIO
from pathlib import Path
from typing import Any

from dotenv import dotenv_values
from dotenv.parser import parse_stream
from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap

POLICY_VALUES = {
    "WEIXIN_ALLOW_ALL_USERS": "0",
    "GATEWAY_ALLOW_ALL_USERS": "false",
    "WEIXIN_DM_POLICY": "disabled",
    "WEIXIN_GROUP_POLICY": "disabled",
    "WEIXIN_BASE_URL": "https://ilinkai.weixin.qq.com",
}
REQUIRED_CREDENTIAL_KEYS = (
    "API_SERVER_KEY",
    "HERMES_DASHBOARD_BASIC_AUTH_USERNAME",
    "HERMES_DASHBOARD_BASIC_AUTH_PASSWORD",
    "HERMES_DASHBOARD_BASIC_AUTH_SECRET",
)
CREDENTIAL_PATTERNS = {
    "API_SERVER_KEY": re.compile(r"[0-9a-f]{64}"),
    "HERMES_DASHBOARD_BASIC_AUTH_USERNAME": re.compile(r"hermes-[0-9a-f]{16}"),
    "HERMES_DASHBOARD_BASIC_AUTH_PASSWORD": re.compile(r"[0-9a-f]{64}"),
    "HERMES_DASHBOARD_BASIC_AUTH_SECRET": re.compile(r"[0-9a-f]{64}"),
}
KNOWN_PUBLIC_CREDENTIAL_VALUES = frozenset(
    {
        "admin",
        "hermes",
        "3f0d6858ecbec71417f5907d78d2f6c2618e7f57d89c4ebc6e6a71efeb5bc5cb",
        "28765d337208aa3c0b6671cb1969e8cad9c22d7b7967b216",
        "28765d337208aa3c0b6671cb1969e8cad9c22d7b7967b21628765d337208aa3c",
        "scrypt$16384$8$1$QJMs7wfRIelUP6tXKnzgTg==$d4nrKch8xCpKe5pV5hGK5S+CnJrLLF8idO56e58Tlhw=",
    }
)
WEIXIN_PATHS = (
    ("platforms", "weixin"),
    ("gateway", "platforms", "weixin"),
    ("gateway", "weixin"),
    ("weixin",),
)
WEIXIN_VALUES = {
    "dm_policy": "disabled",
    "group_policy": "disabled",
    "base_url": "https://ilinkai.weixin.qq.com",
}
API_SERVER_PATHS = (
    ("platforms", "api_server"),
    ("gateway", "platforms", "api_server"),
    ("gateway", "api_server"),
    ("api_server",),
)
LEADING_BLANK_LINES = re.compile(r"(?:[ \t]*(?:\r\n|\n|\r))*")
OWNED_ENV_KEYS = frozenset((*REQUIRED_CREDENTIAL_KEYS, *POLICY_VALUES.keys()))
PROFILE_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
PROFILE_IDENTITY_MARKERS = (
    "config.yaml",
    ".env",
    "SOUL.md",
    "profile.yaml",
    "auth.json",
    "state.db",
)


class MigrationError(Exception):
    pass


def _dotenv_bindings(text: str, label: str = "data/.env") -> list[Any]:
    body = text.removeprefix("\ufeff")
    bindings = list(parse_stream(StringIO(body)))
    if any(binding.error for binding in bindings):
        raise MigrationError(f"{label} contains invalid dotenv syntax")
    if "".join(binding.original.string for binding in bindings) != body:
        raise MigrationError(f"{label} could not be parsed without losing text")
    return bindings


def _effective_dotenv_values(text: str) -> dict[str, str | None]:
    body = text.removeprefix("\ufeff")
    return dict(dotenv_values(stream=StringIO(body)))


def _assignment_text(binding: Any) -> str:
    original = binding.original.string
    leading = LEADING_BLANK_LINES.match(original)
    return original[leading.end() :] if leading else original


def _plain_assignment(
    binding: Any,
    key: str,
    value: str,
    effective: dict[str, str | None],
) -> bool:
    if binding.key != key or binding.value != value or effective.get(key) != value:
        return False
    assignment = f"{key}={value}"
    return _assignment_text(binding) in {
        assignment,
        f"{assignment}\n",
        f"{assignment}\r\n",
    }


def _declarations(bindings: list[Any]) -> dict[str, list[Any]]:
    declarations = {key: [] for key in OWNED_ENV_KEYS}
    for binding in bindings:
        if binding.key in declarations:
            declarations[binding.key].append(binding)
    return declarations


def _credentials_are_safe(
    declarations: dict[str, list],
    effective: dict[str, str | None],
) -> bool:
    for key in REQUIRED_CREDENTIAL_KEYS:
        bindings = declarations[key]
        if len(bindings) != 1:
            return False
        binding = bindings[0]
        value = binding.value
        if (
            not isinstance(value, str)
            or CREDENTIAL_PATTERNS[key].fullmatch(value) is None
            or value in KNOWN_PUBLIC_CREDENTIAL_VALUES
            or not _plain_assignment(binding, key, value, effective)
        ):
            return False
    return True


def _policy_is_canonical(
    declarations: dict[str, list],
    effective: dict[str, str | None],
) -> bool:
    for key, expected in POLICY_VALUES.items():
        bindings = declarations[key]
        if len(bindings) != 1 or not _plain_assignment(
            bindings[0], key, expected, effective
        ):
            return False
    return True


def _line_ending(text: str) -> str:
    index = text.find("\n")
    return "\r\n" if index > 0 and text[index - 1] == "\r" else "\n"


def _generated_credential(key: str) -> str:
    if key == "HERMES_DASHBOARD_BASIC_AUTH_USERNAME":
        prefix = "hermes-"
        return prefix + secrets.token_hex(8)
    return secrets.token_hex(32)


def _canonical_credential_values(
    declarations: dict[str, list],
    effective: dict[str, str | None],
    rotate_credentials: frozenset[str] = frozenset(),
) -> dict[str, str]:
    values: dict[str, str] = {}
    for key in REQUIRED_CREDENTIAL_KEYS:
        bindings = declarations[key]
        if len(bindings) == 1:
            value = bindings[0].value
        else:
            value = None
        if (
            key not in rotate_credentials
            and isinstance(value, str)
            and CREDENTIAL_PATTERNS[key].fullmatch(value) is not None
            and value not in KNOWN_PUBLIC_CREDENTIAL_VALUES
            and _plain_assignment(bindings[0], key, value, effective)
        ):
            values[key] = value
        else:
            values[key] = _generated_credential(key)
    return values


def _leading_blank_lines(binding: Any) -> str:
    original = binding.original.string
    lead = original[: len(original) - len(original.lstrip(" \t\r\n"))]
    line_end = lead.rfind("\n")
    return lead[: line_end + 1] if line_end >= 0 else ""


def _migrate_env(
    text: str,
    label: str = "data/.env",
    rotate_credentials: frozenset[str] = frozenset(),
) -> str:
    bindings = _dotenv_bindings(text, label)
    effective = _effective_dotenv_values(text)
    declarations = _declarations(bindings)
    if (
        not rotate_credentials
        and _credentials_are_safe(declarations, effective)
        and _policy_is_canonical(declarations, effective)
    ):
        return text

    credential_values = _canonical_credential_values(
        declarations, effective, rotate_credentials
    )
    retained = []
    for binding in bindings:
        if binding.key in OWNED_ENV_KEYS:
            retained.append(_leading_blank_lines(binding))
        else:
            retained.append(binding.original.string)
    bom = "\ufeff" if text.startswith("\ufeff") else ""
    output = bom + "".join(retained)
    ending = _line_ending(text)
    if output and not output.endswith(("\n", "\r")):
        output += ending
    output += ending.join(
        [
            *(f"{key}={value}" for key, value in credential_values.items()),
            *(f"{key}={value}" for key, value in POLICY_VALUES.items()),
        ]
    )
    output += ending
    check_bindings = _dotenv_bindings(output, label)
    check_effective = _effective_dotenv_values(output)
    check_declarations = _declarations(check_bindings)
    if not _credentials_are_safe(check_declarations, check_effective):
        raise MigrationError("required generated credentials failed final validation")
    if not _policy_is_canonical(check_declarations, check_effective):
        raise MigrationError("deployment policy failed final validation")
    return output


def _migrated_api_server_key(text: str, label: str) -> str:
    value = _effective_dotenv_values(text).get("API_SERVER_KEY")
    if (
        not isinstance(value, str)
        or CREDENTIAL_PATTERNS["API_SERVER_KEY"].fullmatch(value) is None
        or value in KNOWN_PUBLIC_CREDENTIAL_VALUES
    ):
        raise MigrationError(f"{label} failed API server key final validation")
    return value


def _yaml_round_trip() -> YAML:
    yaml = YAML(typ="rt")
    yaml.preserve_quotes = True
    yaml.width = 4096
    return yaml


def _mapping(value: object, label: str) -> MutableMapping:
    if not isinstance(value, MutableMapping):
        raise MigrationError(f"{label} must be a mapping")
    return value


def _existing_shape(
    root: MutableMapping, path: tuple[str, ...]
) -> MutableMapping | None:
    current = root
    for index, key in enumerate(path):
        if key not in current:
            return None
        if index == len(path) - 1:
            return _mapping(current[key], ".".join(path))
        current = _mapping(current[key], ".".join(path[: index + 1]))
    return None


def _secure_weixin_shape(shape: MutableMapping, label: str) -> None:
    if "extra" not in shape:
        shape["extra"] = CommentedMap()
    extra = _mapping(shape["extra"], f"{label}.extra")
    for key, value in WEIXIN_VALUES.items():
        extra[key] = value
        if key in shape:
            shape[key] = value


def _secure_allow_all(root: MutableMapping) -> None:
    if "allow_all_users" in root:
        root["allow_all_users"] = False
    gateway = _existing_shape(root, ("gateway",))
    if gateway is not None and "allow_all_users" in gateway:
        gateway["allow_all_users"] = False


def _secure_dashboard(root: MutableMapping, label: str) -> None:
    if "dashboard" not in root:
        return
    dashboard = _mapping(root["dashboard"], f"{label}dashboard")
    if "basic_auth" not in dashboard:
        return
    dashboard.pop("basic_auth", None)


def _secure_api_server_shape(shape: MutableMapping, label: str) -> None:
    shape.pop("key", None)
    shape.pop("api_key", None)
    if "extra" in shape:
        extra = _mapping(shape["extra"], f"{label}.extra")
        extra.pop("key", None)
        extra.pop("api_key", None)


def _secure_config(config: MutableMapping) -> None:
    for path in WEIXIN_PATHS:
        shape = _existing_shape(config, path)
        if shape is not None:
            _secure_weixin_shape(shape, ".".join(path))
    for path in API_SERVER_PATHS:
        shape = _existing_shape(config, path)
        if shape is not None:
            _secure_api_server_shape(shape, ".".join(path))
    _secure_allow_all(config)
    _secure_dashboard(config, "")
    gateway = _existing_shape(config, ("gateway",))
    if gateway is not None:
        _secure_dashboard(gateway, "gateway.")


def _config_is_secure(config: MutableMapping) -> bool:
    for path in WEIXIN_PATHS:
        shape = _existing_shape(config, path)
        if shape is None:
            continue
        extra = shape.get("extra")
        if not isinstance(extra, MutableMapping):
            return False
        if any(extra.get(key) != value for key, value in WEIXIN_VALUES.items()):
            return False
        if any(
            key in shape and shape[key] != value for key, value in WEIXIN_VALUES.items()
        ):
            return False

    for path in API_SERVER_PATHS:
        shape = _existing_shape(config, path)
        if shape is None:
            continue
        if "key" in shape or "api_key" in shape:
            return False
        if "extra" in shape:
            extra = shape["extra"]
            if not isinstance(extra, MutableMapping):
                return False
            if "key" in extra or "api_key" in extra:
                return False

    if "allow_all_users" in config and config["allow_all_users"] is not False:
        return False
    gateway = _existing_shape(config, ("gateway",))
    if (
        gateway is not None
        and "allow_all_users" in gateway
        and gateway["allow_all_users"] is not False
    ):
        return False
    return _dashboard_is_secure(config) and (
        gateway is None or _dashboard_is_secure(gateway)
    )


def _dashboard_is_secure(root: MutableMapping) -> bool:
    dashboard = root.get("dashboard")
    if dashboard is None:
        return True
    if not isinstance(dashboard, MutableMapping):
        return False
    return "basic_auth" not in dashboard


def _migrate_yaml(text: str, label: str = "data/config.yaml") -> str:
    yaml = _yaml_round_trip()
    try:
        loaded = yaml.load(text)
    except Exception as error:
        raise MigrationError(f"{label} is invalid") from error
    if loaded is None:
        config = CommentedMap()
    else:
        config = _mapping(loaded, label)

    _secure_config(config)
    if not _config_is_secure(config):
        raise MigrationError(f"{label} could not be secured")

    stream = StringIO()
    yaml.dump(config, stream)
    migrated = stream.getvalue()
    check = yaml.load(migrated)
    if not isinstance(check, MutableMapping) or not _config_is_secure(check):
        raise MigrationError(f"{label} failed final validation")
    return migrated


def _refuse_symlink(path: Path, label: str) -> None:
    is_junction = getattr(path, "is_junction", None)
    if path.is_symlink() or (is_junction is not None and is_junction()):
        raise MigrationError(f"refusing symlinked {label}")


def _read_utf8(path: Path, label: str) -> str:
    try:
        return path.read_bytes().decode("utf-8")
    except UnicodeError as error:
        raise MigrationError(f"{label} must be UTF-8") from error


def _stage(path: Path, data: bytes, mode: int) -> Path:
    descriptor, name = tempfile.mkstemp(
        prefix=f".{path.name}.migration.", dir=path.parent
    )
    temporary = Path(name)
    try:
        os.chmod(temporary, mode)
        with os.fdopen(descriptor, "wb") as stream:
            descriptor = -1
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
    except Exception:
        if descriptor >= 0:
            os.close(descriptor)
        temporary.unlink(missing_ok=True)
        raise
    return temporary


def _commit_atomically(changes: list[tuple[Path, bytes]]) -> None:
    staged: list[tuple[Path, Path, int, int, int, bool]] = []
    backups: dict[Path, Path] = {}
    replaced: list[tuple[Path, bool]] = []
    metadata: dict[Path, tuple[int, int, int]] = {}
    try:
        for path, data in changes:
            existed = path.exists()
            if existed:
                original = path.stat()
                mode = 0o600 if path.name == ".env" else stat.S_IMODE(original.st_mode)
                owner = (original.st_uid, original.st_gid)
            else:
                mode = 0o600
                owner = (
                    os.geteuid() if hasattr(os, "geteuid") else -1,
                    os.getegid() if hasattr(os, "getegid") else -1,
                )
            metadata[path] = (mode, *owner)
            staged.append((path, _stage(path, data, mode), mode, *owner, existed))
        for path, _temporary, _mode, _uid, _gid, existed in staged:
            if existed:
                backups[path] = _stage(path, path.read_bytes(), 0o600)
        for path, temporary, mode, uid, gid, existed in staged:
            os.chmod(temporary, mode)
            chown = getattr(os, "chown", None)
            if chown is not None and getattr(os, "geteuid", lambda: -1)() == 0 and uid >= 0:
                chown(temporary, uid, gid)
            os.replace(temporary, path)
            replaced.append((path, existed))
    except Exception as error:
        for path, existed in reversed(replaced):
            if not existed:
                path.unlink(missing_ok=True)
                continue
            backup = backups.get(path)
            if backup is not None and backup.exists():
                mode, uid, gid = metadata[path]
                os.chmod(backup, mode)
                chown = getattr(os, "chown", None)
                if chown is not None and getattr(os, "geteuid", lambda: -1)() == 0:
                    chown(backup, uid, gid)
                os.replace(backup, path)
        raise MigrationError(
            "persisted security state could not be committed"
        ) from error
    finally:
        for _path, temporary, _mode, _uid, _gid, _existed in staged:
            temporary.unlink(missing_ok=True)
        for backup in backups.values():
            backup.unlink(missing_ok=True)


def _profile_has_identity(profile_home: Path) -> bool:
    return any(
        (profile_home / marker).is_file() or (profile_home / marker).is_symlink()
        for marker in PROFILE_IDENTITY_MARKERS
    )


def _live_profile_homes(data_dir: Path) -> list[Path]:
    profiles_dir = data_dir / "profiles"
    _refuse_symlink(profiles_dir, "profiles directory")
    if not profiles_dir.exists():
        return []
    if not profiles_dir.is_dir():
        raise MigrationError("profiles path is not a directory")
    try:
        entries = sorted(profiles_dir.iterdir())
    except OSError as error:
        raise MigrationError("profiles directory could not be enumerated") from error

    homes: list[Path] = []
    deleted_dir = profiles_dir / ".deleted"
    for entry in entries:
        if entry.name.startswith(".") or entry.name == "default":
            continue
        has_identity = _profile_has_identity(entry)
        if PROFILE_ID.fullmatch(entry.name) is None:
            if has_identity:
                raise MigrationError(f"refusing invalid profile path {entry.name}")
            continue
        if (deleted_dir / entry.name).exists():
            continue
        if not entry.is_dir() or not has_identity:
            continue
        _refuse_symlink(entry, f"profile directory {entry.name}")
        homes.append(entry)
    return homes


def _plan_home_changes(
    home: Path,
    label: str,
    used_api_keys: set[str],
) -> list[tuple[Path, bytes]]:
    _refuse_symlink(home, f"{label} directory")
    if not home.is_dir():
        raise MigrationError(f"{label} directory is missing")

    env_label = f"{label}/.env"
    env_path = home / ".env"
    _refuse_symlink(env_path, env_label)
    if env_path.exists() and not env_path.is_file():
        raise MigrationError(f"{env_label} is not a regular file")
    original_env = _read_utf8(env_path, env_label) if env_path.exists() else ""
    migrated_env = _migrate_env(original_env, env_label)
    api_server_key = _migrated_api_server_key(migrated_env, env_label)
    for _attempt in range(8):
        if api_server_key not in used_api_keys:
            break
        migrated_env = _migrate_env(
            migrated_env,
            env_label,
            rotate_credentials=frozenset({"API_SERVER_KEY"}),
        )
        api_server_key = _migrated_api_server_key(migrated_env, env_label)
    else:
        raise MigrationError(f"{env_label} could not receive a distinct API server key")
    used_api_keys.add(api_server_key)

    config_label = f"{label}/config.yaml"
    config_path = home / "config.yaml"
    _refuse_symlink(config_path, config_label)
    original_config: str | None = None
    migrated_config: str | None = None
    if config_path.exists():
        if not config_path.is_file():
            raise MigrationError(f"{config_label} is not a regular file")
        original_config = _read_utf8(config_path, config_label)
        migrated_config = _migrate_yaml(original_config, config_label)

    changes: list[tuple[Path, bytes]] = []
    env_mode = stat.S_IMODE(env_path.stat().st_mode) if env_path.exists() else 0o600
    if migrated_env != original_env or env_mode != 0o600:
        changes.append((env_path, migrated_env.encode("utf-8")))
    if migrated_config is not None and migrated_config != original_config:
        changes.append((config_path, migrated_config.encode("utf-8")))
    return changes


def migrate(data_dir: Path) -> None:
    _refuse_symlink(data_dir, "data directory")
    if not data_dir.is_dir():
        raise MigrationError("data directory is missing")
    profile_homes = _live_profile_homes(data_dir)
    used_api_keys: set[str] = set()
    changes = _plan_home_changes(data_dir, "data", used_api_keys)
    changes.extend(
        change
        for profile_home in profile_homes
        for change in _plan_home_changes(
            profile_home,
            f"data/profiles/{profile_home.name}",
            used_api_keys,
        )
    )
    if changes:
        _commit_atomically(changes)


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Atomically secure persisted Hermes deployment settings."
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=Path("/opt/data"),
        help="persisted data directory (default: /opt/data)",
    )
    return parser.parse_args()


def main() -> int:
    try:
        migrate(_parse_args().data_dir)
    except MigrationError as error:
        print(f"[migration] ERROR: {error}", file=sys.stderr)
        return 1
    except Exception:  # health: allow BLE001 -- CLI boundary must not expose persisted secrets in tracebacks
        print(
            "[migration] ERROR: deployment security migration failed", file=sys.stderr
        )
        return 1
    print("[migration] Persisted deployment security state is valid")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
