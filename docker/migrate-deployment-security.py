#!/usr/bin/env python3
from __future__ import annotations

import argparse
import os
import re
import stat
import sys
import tempfile
from collections.abc import MutableMapping
from io import StringIO
from pathlib import Path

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
ENV_ASSIGNMENT = re.compile(
    r"^\s*(?:export[ \t]+)?([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$"
)
ENV_BARE_KEY = re.compile(
    r"^\s*(?:export[ \t]+)?([A-Za-z_][A-Za-z0-9_]*)(?:[ \t]+(?:#.*)?)?\s*$"
)


class MigrationError(Exception):
    pass


def _declaration(line: str) -> tuple[str, str | None, str] | None:
    original = line.rstrip("\r\n")
    content = original.lstrip("\ufeff")
    match = ENV_ASSIGNMENT.match(content)
    if match is not None:
        return match.group(1), match.group(2), original
    match = ENV_BARE_KEY.match(content)
    if match is None:
        return None
    return match.group(1), None, original


def _credentials_are_safe(lines: list[str]) -> bool:
    declarations: dict[str, list[tuple[str | None, str]]] = {}
    for line in lines:
        parsed = _declaration(line)
        if parsed is None:
            continue
        key, value, original = parsed
        declarations.setdefault(key, []).append((value, original))

    for key in REQUIRED_CREDENTIAL_KEYS:
        values = declarations.get(key, [])
        if len(values) != 1:
            return False
        value, original = values[0]
        if (
            value is None
            or original != f"{key}={value}"
            or CREDENTIAL_PATTERNS[key].fullmatch(value) is None
            or value in KNOWN_PUBLIC_CREDENTIAL_VALUES
        ):
            return False
    return True


def _policy_is_canonical(lines: list[str]) -> bool:
    assignments = {
        key: []
        for key in POLICY_VALUES
    }
    for line in lines:
        parsed = _declaration(line)
        if parsed is None or parsed[0] not in assignments:
            continue
        key, value, original = parsed
        assignments[key].append((original, value))

    for key, expected in POLICY_VALUES.items():
        values = assignments[key]
        if len(values) != 1:
            return False
        line, value = values[0]
        if line != f"{key}={expected}" or value != expected:
            return False
    return True


def _line_ending(text: str) -> str:
    index = text.find("\n")
    return "\r\n" if index > 0 and text[index - 1] == "\r" else "\n"


def _migrate_env(text: str) -> str:
    lines = text.splitlines(keepends=True)
    if not _credentials_are_safe(lines):
        raise MigrationError(
            "required generated credential is missing, duplicated, or is not a "
            "plain canonical generated value"
        )
    if _policy_is_canonical(lines):
        return text

    retained = []
    for line in lines:
        parsed = _declaration(line)
        if parsed is None or parsed[0] not in POLICY_VALUES:
            retained.append(line)
    output = "".join(retained)
    ending = _line_ending(text)
    if output and not output.endswith(("\n", "\r")):
        output += ending
    output += ending.join(f"{key}={value}" for key, value in POLICY_VALUES.items())
    output += ending
    if not _credentials_are_safe(output.splitlines(keepends=True)):
        raise MigrationError("required generated credentials failed final validation")
    if not _policy_is_canonical(output.splitlines(keepends=True)):
        raise MigrationError("deployment policy failed final validation")
    return output


def _yaml_round_trip() -> YAML:
    yaml = YAML(typ="rt")
    yaml.preserve_quotes = True
    yaml.width = 4096
    return yaml


def _mapping(value: object, label: str) -> MutableMapping:
    if not isinstance(value, MutableMapping):
        raise MigrationError(f"{label} must be a mapping")
    return value


def _existing_shape(root: MutableMapping, path: tuple[str, ...]) -> MutableMapping | None:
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


def _secure_config(config: MutableMapping) -> None:
    for path in WEIXIN_PATHS:
        shape = _existing_shape(config, path)
        if shape is not None:
            _secure_weixin_shape(shape, ".".join(path))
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
        if any(key in shape and shape[key] != value for key, value in WEIXIN_VALUES.items()):
            return False

    if "allow_all_users" in config and config["allow_all_users"] is not False:
        return False
    gateway = _existing_shape(config, ("gateway",))
    if gateway is not None and "allow_all_users" in gateway and gateway["allow_all_users"] is not False:
        return False
    return _dashboard_is_secure(config) and (gateway is None or _dashboard_is_secure(gateway))


def _dashboard_is_secure(root: MutableMapping) -> bool:
    dashboard = root.get("dashboard")
    if dashboard is None:
        return True
    if not isinstance(dashboard, MutableMapping):
        return False
    return "basic_auth" not in dashboard


def _migrate_yaml(text: str) -> str:
    yaml = _yaml_round_trip()
    try:
        loaded = yaml.load(text)
    except Exception as error:
        raise MigrationError("data/config.yaml is invalid") from error
    if loaded is None:
        config = CommentedMap()
    else:
        config = _mapping(loaded, "data/config.yaml")

    _secure_config(config)
    if not _config_is_secure(config):
        raise MigrationError("data/config.yaml could not be secured")

    stream = StringIO()
    yaml.dump(config, stream)
    migrated = stream.getvalue()
    check = yaml.load(migrated)
    if not isinstance(check, MutableMapping) or not _config_is_secure(check):
        raise MigrationError("data/config.yaml failed final validation")
    return migrated


def _refuse_symlink(path: Path, label: str) -> None:
    if path.is_symlink():
        raise MigrationError(f"refusing symlinked {label}")


def _read_utf8(path: Path, label: str) -> str:
    try:
        return path.read_bytes().decode("utf-8")
    except UnicodeError as error:
        raise MigrationError(f"{label} must be UTF-8") from error


def _stage(path: Path, data: bytes, mode: int) -> Path:
    descriptor, name = tempfile.mkstemp(prefix=f".{path.name}.migration.", dir=path.parent)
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
    staged: list[tuple[Path, Path, int, int, int]] = []
    backups: dict[Path, Path] = {}
    replaced: list[Path] = []
    metadata: dict[Path, tuple[int, int, int]] = {}
    try:
        for path, data in changes:
            original = path.stat()
            mode = stat.S_IMODE(original.st_mode)
            owner = (original.st_uid, original.st_gid)
            metadata[path] = (mode, *owner)
            staged.append((path, _stage(path, data, mode), mode, *owner))
        for path, _temporary, _mode, _uid, _gid in staged:
            backups[path] = _stage(path, path.read_bytes(), 0o600)
        for path, temporary, mode, uid, gid in staged:
            os.chmod(temporary, mode)
            if getattr(os, "geteuid", lambda: -1)() == 0:
                os.chown(temporary, uid, gid)
            os.replace(temporary, path)
            replaced.append(path)
    except Exception as error:
        for path in reversed(replaced):
            backup = backups.get(path)
            if backup is not None and backup.exists():
                mode, uid, gid = metadata[path]
                os.chmod(backup, mode)
                if getattr(os, "geteuid", lambda: -1)() == 0:
                    os.chown(backup, uid, gid)
                os.replace(backup, path)
        raise MigrationError("persisted security state could not be committed") from error
    finally:
        for _path, temporary, _mode, _uid, _gid in staged:
            temporary.unlink(missing_ok=True)
        for backup in backups.values():
            backup.unlink(missing_ok=True)


def migrate(data_dir: Path) -> None:
    _refuse_symlink(data_dir, "data directory")
    if not data_dir.is_dir():
        raise MigrationError("data directory is missing")

    env_path = data_dir / ".env"
    _refuse_symlink(env_path, "data/.env")
    if not env_path.is_file():
        raise MigrationError("data/.env is missing")
    original_env = _read_utf8(env_path, "data/.env")
    migrated_env = _migrate_env(original_env)

    config_path = data_dir / "config.yaml"
    _refuse_symlink(config_path, "data/config.yaml")
    original_config: str | None = None
    migrated_config: str | None = None
    if config_path.exists():
        if not config_path.is_file():
            raise MigrationError("data/config.yaml is not a regular file")
        original_config = _read_utf8(config_path, "data/config.yaml")
        migrated_config = _migrate_yaml(original_config)

    changes = []
    if migrated_env != original_env:
        changes.append((env_path, migrated_env.encode("utf-8")))
    if migrated_config is not None and migrated_config != original_config:
        changes.append((config_path, migrated_config.encode("utf-8")))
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
        print("[migration] ERROR: deployment security migration failed", file=sys.stderr)
        return 1
    print("[migration] Persisted deployment security state is valid")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
