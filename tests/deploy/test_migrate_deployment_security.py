from __future__ import annotations

import importlib.util
import os
import re
import stat
import subprocess
import sys
from collections.abc import Iterator
from io import StringIO
from pathlib import Path

import pytest
from dotenv import dotenv_values
from ruamel.yaml import YAML

ROOT = Path(__file__).resolve().parents[2]
MIGRATION = ROOT / "docker" / "migrate-deployment-security.py"
CANONICAL_URL = "https://ilinkai.weixin.qq.com"
POLICY_VALUES = {
    "WEIXIN_ALLOW_ALL_USERS": "0",
    "GATEWAY_ALLOW_ALL_USERS": "false",
    "WEIXIN_DM_POLICY": "disabled",
    "WEIXIN_GROUP_POLICY": "disabled",
    "WEIXIN_BASE_URL": CANONICAL_URL,
}
REQUIRED_CREDENTIALS = {
    "API_SERVER_KEY": "a" * 64,
    "HERMES_DASHBOARD_BASIC_AUTH_USERNAME": "hermes-" + "1" * 16,
    "HERMES_DASHBOARD_BASIC_AUTH_PASSWORD": "b" * 64,
    "HERMES_DASHBOARD_BASIC_AUTH_SECRET": "c" * 64,
}
KNOWN_LEGACY_VALUES = (
    (
        "API_SERVER_KEY",
        "3f0d6858ecbec71417f5907d78d2f6c2618e7f57d89c4ebc6e6a71efeb5bc5cb",
    ),
    (
        "API_SERVER_KEY",
        "28765d337208aa3c0b6671cb1969e8cad9c22d7b7967b216",
    ),
    ("HERMES_DASHBOARD_BASIC_AUTH_USERNAME", "admin"),
    ("HERMES_DASHBOARD_BASIC_AUTH_PASSWORD", "hermes"),
    (
        "HERMES_DASHBOARD_BASIC_AUTH_SECRET",
        "28765d337208aa3c0b6671cb1969e8cad9c22d7b7967b21628765d337208aa3c",
    ),
    (
        "HERMES_DASHBOARD_BASIC_AUTH_PASSWORD",
        "scrypt$16384$8$1$QJMs7wfRIelUP6tXKnzgTg==$d4nrKch8xCpKe5pV5hGK5S+CnJrLLF8idO56e58Tlhw=",
    ),
)


def _env_assignments(path: Path) -> dict[str, list[str]]:
    values: dict[str, list[str]] = {}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        key, separator, value = line.partition("=")
        if separator:
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
                value = value[1:-1]
            values.setdefault(key.strip(), []).append(value)
    return values


def _write_valid_env(data_dir: Path) -> Path:
    data_dir.mkdir(parents=True, exist_ok=True)
    path = data_dir / ".env"
    lines = [
        *(f"{key}={value}" for key, value in REQUIRED_CREDENTIALS.items()),
        *(f"{key}={value}" for key, value in POLICY_VALUES.items()),
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _run_migration(data_dir: Path) -> subprocess.CompletedProcess[str]:
    environment = os.environ.copy()
    environment.pop("PYTHONWARNINGS", None)
    return subprocess.run(
        [sys.executable, str(MIGRATION), "--data-dir", str(data_dir)],
        cwd=ROOT,
        env=environment,
        text=True,
        capture_output=True,
        check=False,
    )


def _yaml_load(path: Path):
    yaml = YAML(typ="safe")
    return yaml.load(path.read_text(encoding="utf-8"))


def _migration_module():
    spec = importlib.util.spec_from_file_location(
        "migrate_deployment_security", MIGRATION
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _weixin_shapes(config: dict) -> Iterator[tuple[str, dict]]:
    yield "platforms.weixin", config["platforms"]["weixin"]
    yield "gateway.platforms.weixin", config["gateway"]["platforms"]["weixin"]
    yield "gateway.weixin", config["gateway"]["weixin"]
    yield "weixin", config["weixin"]


def test_migration_owns_exact_env_policy_and_preserves_unrelated_lines(
    tmp_path: Path,
) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    env_file = data_dir / ".env"
    original_lines = [
        "# retained comment",
        " export WEIXIN_ALLOW_ALL_USERS = true",
        "UNRELATED_SETTING=keep-exactly",
        f"API_SERVER_KEY={REQUIRED_CREDENTIALS['API_SERVER_KEY']}",
        (
            "HERMES_DASHBOARD_BASIC_AUTH_USERNAME="
            f"{REQUIRED_CREDENTIALS['HERMES_DASHBOARD_BASIC_AUTH_USERNAME']}"
        ),
        (
            "HERMES_DASHBOARD_BASIC_AUTH_PASSWORD="
            f"{REQUIRED_CREDENTIALS['HERMES_DASHBOARD_BASIC_AUTH_PASSWORD']}"
        ),
        (
            "HERMES_DASHBOARD_BASIC_AUTH_SECRET="
            f"{REQUIRED_CREDENTIALS['HERMES_DASHBOARD_BASIC_AUTH_SECRET']}"
        ),
        "WEIXIN_DM_POLICY=open",
        "WEIXIN_GROUP_POLICY=allowlist",
        "WEIXIN_BASE_URL=http://127.0.0.1:8000",
        "GATEWAY_ALLOW_ALL_USERS=1",
        "WEIXIN_ALLOW_ALL_USERS=1",
        "TRAILING_SETTING=still-here",
    ]
    env_file.write_bytes(("\r\n".join(original_lines) + "\r\n").encode())

    first = _run_migration(data_dir)
    assert first.returncode == 0, first.stderr

    values = _env_assignments(env_file)
    for key, value in POLICY_VALUES.items():
        assert values[key] == [value]
    for key, value in REQUIRED_CREDENTIALS.items():
        assert values[key] == [value]
    retained = [
        line
        for line in env_file.read_text(encoding="utf-8").splitlines()
        if line.split("=", 1)[0].strip().removeprefix("export ").strip()
        not in (*POLICY_VALUES, *REQUIRED_CREDENTIALS)
    ]
    assert retained == [
        "# retained comment",
        "UNRELATED_SETTING=keep-exactly",
        "TRAILING_SETTING=still-here",
    ]
    migrated = env_file.read_bytes()
    assert all(
        value not in (first.stdout + first.stderr)
        for value in REQUIRED_CREDENTIALS.values()
    )

    second = _run_migration(data_dir)
    assert second.returncode == 0, second.stderr
    assert env_file.read_bytes() == migrated


@pytest.mark.parametrize(("key", "legacy_value"), KNOWN_LEGACY_VALUES)
def test_migration_rotates_known_public_credentials_without_exposing_them(
    tmp_path: Path,
    key: str,
    legacy_value: str,
) -> None:
    data_dir = tmp_path / "data"
    env_file = _write_valid_env(data_dir)
    assignments = env_file.read_text(encoding="utf-8").splitlines()
    env_file.write_text(
        "\n".join(
            f'{item_key}="{legacy_value}"' if item_key == key else line
            for line in assignments
            for item_key in [line.partition("=")[0]]
        )
        + "\n",
        encoding="utf-8",
    )
    env_file.write_text(
        env_file.read_text(encoding="utf-8").replace(
            "WEIXIN_ALLOW_ALL_USERS=0", "WEIXIN_ALLOW_ALL_USERS=1"
        ),
        encoding="utf-8",
    )
    result = _run_migration(data_dir)

    assert result.returncode == 0, result.stderr
    assignments = _env_assignments(env_file)
    assert len(assignments[key]) == 1
    assert assignments[key][0] != legacy_value
    assert (
        re.fullmatch(r"hermes-[0-9a-f]{16}", assignments[key][0])
        if key == "HERMES_DASHBOARD_BASIC_AUTH_USERNAME"
        else re.fullmatch(r"[0-9a-f]{64}", assignments[key][0])
    )
    assert legacy_value not in (result.stdout + result.stderr)
    migrated = env_file.read_bytes()
    second = _run_migration(data_dir)
    assert second.returncode == 0, second.stderr
    assert env_file.read_bytes() == migrated


def test_migration_secures_every_weixin_shape_and_dashboard_alias(
    tmp_path: Path,
) -> None:
    data_dir = tmp_path / "data"
    env_file = _write_valid_env(data_dir)
    config_path = data_dir / "config.yaml"
    config_path.write_text(
        """# retained YAML comment
allow_all_users: true
unrelated:
  nested: [one, two]
dashboard:
  basic_auth:
    username: public-admin
    password: public-password
    password_hash: public-hash
    secret: public-secret
    session_ttl_seconds: 1234
  retained_dashboard: yes
platforms:
  weixin:
    enabled: true
    dm_policy: open
    group_policy: allowlist
    base_url: http://127.0.0.1:1
    extra:
      dm_policy: pairing
      group_policy: open
      base_url: http://169.254.169.254/latest
      retained_extra: keep-platforms
    retained_platform: keep-platforms
gateway:
  allow_all_users: "true"
  retained_gateway: keep-gateway
  dashboard:
    basic_auth:
      username: nested-admin
      secret: nested-secret
      retained_auth: keep-nested-auth
  platforms:
    weixin:
      dm_policy: open
      extra:
        dm_policy: allowlist
        group_policy: open
        base_url: http://localhost
        retained_extra: keep-gateway-platforms
  weixin:
    group_policy: open
    extra:
      base_url: http://10.0.0.1
      dm_policy: pairing
      group_policy: allowlist
      retained_extra: keep-gateway-weixin
weixin:
  base_url: https://untrusted.example
  extra:
    dm_policy: open
    group_policy: open
    base_url: https://ilinkai.wechat.com
    retained_extra: keep-top-weixin
""",
        encoding="utf-8",
    )
    output_before = env_file.read_text(encoding="utf-8")

    first = _run_migration(data_dir)
    assert first.returncode == 0, first.stderr
    assert env_file.read_text(encoding="utf-8") == output_before

    config_text = config_path.read_text(encoding="utf-8")
    assert "# retained YAML comment" in config_text
    config = _yaml_load(config_path)
    assert config["allow_all_users"] is False
    assert config["gateway"]["allow_all_users"] is False
    assert config["unrelated"] == {"nested": ["one", "two"]}

    for label, shape in _weixin_shapes(config):
        assert shape["extra"]["dm_policy"] == "disabled", label
        assert shape["extra"]["group_policy"] == "disabled", label
        assert shape["extra"]["base_url"] == CANONICAL_URL, label
        for direct_key, expected in (
            ("dm_policy", "disabled"),
            ("group_policy", "disabled"),
            ("base_url", CANONICAL_URL),
        ):
            if direct_key in shape:
                assert shape[direct_key] == expected, f"{label}.{direct_key}"
    assert config["platforms"]["weixin"]["extra"]["retained_extra"] == "keep-platforms"
    assert config["platforms"]["weixin"]["retained_platform"] == "keep-platforms"
    assert config["gateway"]["retained_gateway"] == "keep-gateway"
    assert (
        config["gateway"]["platforms"]["weixin"]["extra"]["retained_extra"]
        == "keep-gateway-platforms"
    )
    assert (
        config["gateway"]["weixin"]["extra"]["retained_extra"] == "keep-gateway-weixin"
    )
    assert config["weixin"]["extra"]["retained_extra"] == "keep-top-weixin"

    for dashboard in (config["dashboard"], config["gateway"]["dashboard"]):
        assert "basic_auth" not in dashboard

    migrated = config_path.read_bytes()
    second = _run_migration(data_dir)
    assert second.returncode == 0, second.stderr
    assert config_path.read_bytes() == migrated


@pytest.mark.parametrize(
    "shape_path",
    (
        ("platforms", "weixin"),
        ("gateway", "platforms", "weixin"),
        ("gateway", "weixin"),
        ("weixin",),
    ),
)
@pytest.mark.parametrize(
    "base_url",
    (
        "http://localhost",
        "http://127.0.0.1:9000",
        "http://169.254.169.254/latest",
        "https://attacker.example/api",
        "https://ilinkai.wechat.com/",
    ),
)
def test_migration_canonicalizes_every_ssrf_alias(
    tmp_path: Path,
    shape_path: tuple[str, ...],
    base_url: str,
) -> None:
    data_dir = tmp_path / "data"
    _write_valid_env(data_dir)
    config: dict = {}
    parent = config
    for part in shape_path[:-1]:
        parent = parent.setdefault(part, {})
    parent[shape_path[-1]] = {
        "dm_policy": "open",
        "group_policy": "allowlist",
        "base_url": base_url,
        "extra": {
            "dm_policy": "open",
            "group_policy": "open",
            "base_url": base_url,
            "retained": True,
        },
    }
    yaml = YAML()
    config_path = data_dir / "config.yaml"
    with config_path.open("w", encoding="utf-8") as stream:
        yaml.dump(config, stream)

    result = _run_migration(data_dir)
    assert result.returncode == 0, result.stderr

    migrated = _yaml_load(config_path)
    shape = migrated
    for part in shape_path:
        shape = shape[part]
    assert shape["dm_policy"] == "disabled"
    assert shape["group_policy"] == "disabled"
    assert shape["base_url"] == CANONICAL_URL
    assert shape["extra"] == {
        "dm_policy": "disabled",
        "group_policy": "disabled",
        "base_url": CANONICAL_URL,
        "retained": True,
    }


def test_migration_rejects_invalid_yaml_before_writing_either_file(
    tmp_path: Path,
) -> None:
    data_dir = tmp_path / "data"
    env_file = _write_valid_env(data_dir)
    env_file.write_text(
        env_file.read_text(encoding="utf-8").replace(
            "WEIXIN_ALLOW_ALL_USERS=0", "WEIXIN_ALLOW_ALL_USERS=1"
        ),
        encoding="utf-8",
    )
    config_path = data_dir / "config.yaml"
    config_path.write_text(
        "platforms:\n  weixin: scalar-is-invalid\n",
        encoding="utf-8",
    )
    env_before = env_file.read_bytes()
    config_before = config_path.read_bytes()

    result = _run_migration(data_dir)

    assert result.returncode != 0
    assert env_file.read_bytes() == env_before
    assert config_path.read_bytes() == config_before


def test_migration_rotates_duplicate_generated_credential(
    tmp_path: Path,
) -> None:
    data_dir = tmp_path / "data"
    env_file = _write_valid_env(data_dir)
    env_file.write_text(
        env_file.read_text(encoding="utf-8") + "API_SERVER_KEY=second-generated-key\n",
        encoding="utf-8",
    )
    result = _run_migration(data_dir)

    assert result.returncode == 0, result.stderr
    values = _env_assignments(env_file)["API_SERVER_KEY"]
    assert len(values) == 1
    assert re.fullmatch(r"[0-9a-f]{64}", values[0])
    assert "second-generated-key" not in env_file.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("key", "source_value", "effective_value"),
    (
        (
            "API_SERVER_KEY",
            f'"{REQUIRED_CREDENTIALS["API_SERVER_KEY"]}"',
            REQUIRED_CREDENTIALS["API_SERVER_KEY"],
        ),
        (
            "HERMES_DASHBOARD_BASIC_AUTH_USERNAME",
            "hermes # old",
            "hermes",
        ),
        (
            "HERMES_DASHBOARD_BASIC_AUTH_USERNAME",
            "'admin'",
            "admin",
        ),
        (
            "HERMES_DASHBOARD_BASIC_AUTH_PASSWORD",
            r'"line\nbreak"',
            "line\nbreak",
        ),
        (
            "HERMES_DASHBOARD_BASIC_AUTH_SECRET",
            "${PUBLIC_SECRET}",
            "d" * 64,
        ),
    ),
)
def test_migration_rotates_noncanonical_runtime_equivalent_credentials(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    key: str,
    source_value: str,
    effective_value: str,
) -> None:
    monkeypatch.setenv("PUBLIC_SECRET", "d" * 64)
    data_dir = tmp_path / "data"
    env_file = _write_valid_env(data_dir)
    original = env_file.read_text(encoding="utf-8")
    modified = original.replace(
        f"{key}={REQUIRED_CREDENTIALS[key]}", f"{key}={source_value}"
    )
    modified = modified.replace(
        "WEIXIN_ALLOW_ALL_USERS=0",
        "WEIXIN_ALLOW_ALL_USERS=1",
    )
    env_file.write_text(modified, encoding="utf-8")
    assert dotenv_values(stream=StringIO(modified))[key] == effective_value
    result = _run_migration(data_dir)

    assert result.returncode == 0, result.stderr
    assignments = _env_assignments(env_file)
    assert len(assignments[key]) == 1
    assert assignments[key][0] != effective_value
    assert (
        re.fullmatch(r"hermes-[0-9a-f]{16}", assignments[key][0])
        if key == "HERMES_DASHBOARD_BASIC_AUTH_USERNAME"
        else re.fullmatch(r"[0-9a-f]{64}", assignments[key][0])
    )
    assert effective_value not in (result.stdout + result.stderr)


def test_migration_rewrites_bare_policy_declarations(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    env_file = _write_valid_env(data_dir)
    env_file.write_text(
        env_file.read_text(encoding="utf-8")
        + "export WEIXIN_BASE_URL # stale declaration\n",
        encoding="utf-8",
    )

    result = _run_migration(data_dir)

    assert result.returncode == 0, result.stderr
    lines = env_file.read_text(encoding="utf-8").splitlines()
    assert lines.count(f"WEIXIN_BASE_URL={CANONICAL_URL}") == 1
    assert not any(line.startswith("export WEIXIN_BASE_URL") for line in lines)


def test_migration_rolls_back_both_files_if_atomic_commit_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    data_dir = tmp_path / "data"
    env_file = _write_valid_env(data_dir)
    env_file.write_text(
        env_file.read_text(encoding="utf-8").replace(
            "WEIXIN_ALLOW_ALL_USERS=0",
            "WEIXIN_ALLOW_ALL_USERS=1",
        ),
        encoding="utf-8",
    )
    config_path = data_dir / "config.yaml"
    config_path.write_text(
        "weixin:\n  extra:\n    dm_policy: open\n",
        encoding="utf-8",
    )
    env_before = env_file.read_bytes()
    config_before = config_path.read_bytes()
    migration = _migration_module()
    real_replace = migration.os.replace
    replace_count = 0

    def fail_second_replace(source, destination):
        nonlocal replace_count
        replace_count += 1
        if replace_count == 2:
            raise OSError("simulated second-file failure")
        real_replace(source, destination)

    monkeypatch.setattr(migration.os, "replace", fail_second_replace)

    with pytest.raises(migration.MigrationError):
        migration.migrate(data_dir)

    assert replace_count >= 3
    assert env_file.read_bytes() == env_before
    assert config_path.read_bytes() == config_before
    assert not list(data_dir.glob(".*.migration.*"))


def test_migration_generates_missing_credentials_before_writing_config(
    tmp_path: Path,
) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    env_file = data_dir / ".env"
    env_file.write_text(
        "API_SERVER_KEY=\nUNRELATED=keep\n",
        encoding="utf-8",
    )
    config_path = data_dir / "config.yaml"
    config_path.write_text(
        "weixin:\n  extra:\n    dm_policy: open\n",
        encoding="utf-8",
    )
    result = _run_migration(data_dir)

    assert result.returncode == 0, result.stderr
    assignments = _env_assignments(env_file)
    assert re.fullmatch(r"[0-9a-f]{64}", assignments["API_SERVER_KEY"][0])
    assert re.fullmatch(
        r"hermes-[0-9a-f]{16}",
        assignments["HERMES_DASHBOARD_BASIC_AUTH_USERNAME"][0],
    )
    assert re.fullmatch(
        r"[0-9a-f]{64}",
        assignments["HERMES_DASHBOARD_BASIC_AUTH_PASSWORD"][0],
    )
    assert re.fullmatch(
        r"[0-9a-f]{64}",
        assignments["HERMES_DASHBOARD_BASIC_AUTH_SECRET"][0],
    )
    assert _yaml_load(config_path)["weixin"]["extra"]["dm_policy"] == "disabled"


def test_migration_removes_quoted_key_override_and_keeps_unrelated_multiline_value(
    tmp_path: Path,
) -> None:
    data_dir = tmp_path / "data"
    env_file = _write_valid_env(data_dir)
    original = env_file.read_text(encoding="utf-8")
    pem = (
        'TLS_KEY="-----BEGIN SCRATCH-----\n'
        "API_SERVER_KEY=look-alike-inside-value\n"
        '-----END SCRATCH-----"\n'
    )
    modified = original.replace(
        f"API_SERVER_KEY={REQUIRED_CREDENTIALS['API_SERVER_KEY']}\n",
        (
            f"API_SERVER_KEY={REQUIRED_CREDENTIALS['API_SERVER_KEY']}\n"
            "'API_SERVER_KEY'=public-override\n"
        ),
    )
    env_file.write_text("export NOTE=preserved\n" + pem + modified, encoding="utf-8")
    assert dotenv_values(env_file)["API_SERVER_KEY"] == "public-override"

    result = _run_migration(data_dir)

    assert result.returncode == 0, result.stderr
    migrated = env_file.read_text(encoding="utf-8")
    assert "export NOTE=preserved\n" in migrated
    assert pem in migrated
    assert "'API_SERVER_KEY'" not in migrated
    assert dotenv_values(env_file)["API_SERVER_KEY"] != "public-override"
    lines = migrated.splitlines()
    assert (
        sum(
            re.fullmatch(r"API_SERVER_KEY=[0-9a-f]{64}", line) is not None
            for line in lines
        )
        == 1
    )
    stable = env_file.read_bytes()
    assert _run_migration(data_dir).returncode == 0
    assert env_file.read_bytes() == stable


@pytest.mark.platforms("posix")
def test_migration_restricts_existing_env_permissions(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    env_file = data_dir / ".env"
    env_file.write_text(_canonical_env(), encoding="utf-8")
    env_file.chmod(0o644)

    migration.migrate(data_dir)

    assert stat.S_IMODE(env_file.stat().st_mode) == 0o600


def test_migration_replaces_only_owned_multiline_binding(
    tmp_path: Path,
) -> None:
    data_dir = tmp_path / "data"
    env_file = _write_valid_env(data_dir)
    original = env_file.read_text(encoding="utf-8")
    password = REQUIRED_CREDENTIALS["HERMES_DASHBOARD_BASIC_AUTH_PASSWORD"]
    unrelated = (
        'PRIVATE_NOTE="first line\n'
        "HERMES_DASHBOARD_BASIC_AUTH_PASSWORD=look-alike\n"
        'last line"\n'
    )
    env_file.write_text(
        unrelated
        + original.replace(
            f"HERMES_DASHBOARD_BASIC_AUTH_PASSWORD={password}\n",
            'HERMES_DASHBOARD_BASIC_AUTH_PASSWORD="line one\nline two"\n',
        ),
        encoding="utf-8",
    )

    result = _run_migration(data_dir)

    assert result.returncode == 0, result.stderr
    migrated = env_file.read_text(encoding="utf-8")
    assert unrelated in migrated
    assert "line one\nline two" not in migrated
    password_lines = [
        line
        for line in migrated.splitlines()
        if re.fullmatch(r"HERMES_DASHBOARD_BASIC_AUTH_PASSWORD=[0-9a-f]{64}", line)
    ]
    assert len(password_lines) == 1
    assert re.fullmatch(
        r"HERMES_DASHBOARD_BASIC_AUTH_PASSWORD=[0-9a-f]{64}",
        password_lines[0],
    )


def test_migration_secures_live_named_profile_state_and_is_idempotent(
    tmp_path: Path,
) -> None:
    data_dir = tmp_path / "data"
    root_env = _write_valid_env(data_dir)
    root_env.write_text(
        root_env.read_text(encoding="utf-8").replace(
            "WEIXIN_ALLOW_ALL_USERS=0", "WEIXIN_ALLOW_ALL_USERS=1"
        ),
        encoding="utf-8",
    )
    root_config = data_dir / "config.yaml"
    root_config.write_text(
        "gateway:\n  allow_all_users: true\n",
        encoding="utf-8",
    )

    profile_dir = data_dir / "profiles" / "worker"
    profile_env = _write_valid_env(profile_dir)
    profile_env.write_text(
        profile_env.read_text(encoding="utf-8")
        .replace(
            REQUIRED_CREDENTIALS["API_SERVER_KEY"],
            "3f0d6858ecbec71417f5907d78d2f6c2618e7f57d89c4ebc6e6a71efeb5bc5cb",
        )
        .replace("WEIXIN_ALLOW_ALL_USERS=0", "WEIXIN_ALLOW_ALL_USERS=1"),
        encoding="utf-8",
    )
    profile_config = profile_dir / "config.yaml"
    profile_config.write_text(
        (
            "allow_all_users: true\n"
            "weixin:\n"
            "  dm_policy: open\n"
            "  group_policy: open\n"
            "  base_url: http://127.0.0.1:8000\n"
            "platforms:\n"
            "  api_server:\n"
            "    api_key: public-profile-api-key\n"
            "    extra:\n"
            "      key: public-profile-api-key\n"
            "      retained: keep-api-server\n"
        ),
        encoding="utf-8",
    )

    result = _run_migration(data_dir)

    assert result.returncode == 0, result.stderr
    for env_path in (root_env, profile_env):
        assignments = _env_assignments(env_path)
        for key, value in POLICY_VALUES.items():
            assert assignments[key] == [value]
        assert len(assignments["API_SERVER_KEY"]) == 1
        assert re.fullmatch(r"[0-9a-f]{64}", assignments["API_SERVER_KEY"][0])
    assert (
        _env_assignments(profile_env)["API_SERVER_KEY"][0]
        != "3f0d6858ecbec71417f5907d78d2f6c2618e7f57d89c4ebc6e6a71efeb5bc5cb"
    )
    for config_path in (root_config, profile_config):
        config = _yaml_load(config_path)
        assert config.get("allow_all_users", False) is False
        assert config.get("gateway", {}).get("allow_all_users", False) is False
        if "weixin" in config:
            assert config["weixin"]["dm_policy"] == "disabled"
            assert config["weixin"]["group_policy"] == "disabled"
            assert config["weixin"]["base_url"] == CANONICAL_URL
        if "platforms" in config and "api_server" in config["platforms"]:
            assert "api_key" not in config["platforms"]["api_server"]
            assert "key" not in config["platforms"]["api_server"]["extra"]
            assert (
                config["platforms"]["api_server"]["extra"]["retained"]
                == "keep-api-server"
            )

    migrated = {
        path: path.read_bytes()
        for path in (root_env, root_config, profile_env, profile_config)
    }
    second = _run_migration(data_dir)
    assert second.returncode == 0, second.stderr
    assert all(path.read_bytes() == contents for path, contents in migrated.items())


def test_migration_rotates_reused_api_keys_across_live_homes(
    tmp_path: Path,
) -> None:
    data_dir = tmp_path / "data"
    root_env = _write_valid_env(data_dir)
    profile_envs = [
        _write_valid_env(data_dir / "profiles" / name) for name in ("alpha", "beta")
    ]
    homes = (root_env, *profile_envs)

    result = _run_migration(data_dir)

    assert result.returncode == 0, result.stderr
    keys = [_env_assignments(path)["API_SERVER_KEY"][0] for path in homes]
    assert len(set(keys)) == len(keys)
    assert keys[0] == REQUIRED_CREDENTIALS["API_SERVER_KEY"]
    assert all(key != REQUIRED_CREDENTIALS["API_SERVER_KEY"] for key in keys[1:])
    stable = {path: path.read_bytes() for path in homes}

    second = _run_migration(data_dir)
    assert second.returncode == 0, second.stderr
    assert all(path.read_bytes() == contents for path, contents in stable.items())


@pytest.mark.parametrize(
    "shape_path",
    (
        ("platforms", "api_server"),
        ("gateway", "platforms", "api_server"),
        ("gateway", "api_server"),
        ("api_server",),
    ),
)
def test_migration_removes_every_api_server_key_alias(
    tmp_path: Path,
    shape_path: tuple[str, ...],
) -> None:
    data_dir = tmp_path / "data"
    _write_valid_env(data_dir)
    config: dict = {}
    parent = config
    for part in shape_path[:-1]:
        parent = parent.setdefault(part, {})
    parent[shape_path[-1]] = {
        "key": "public-direct-key",
        "api_key": "public-typed-key",
        "extra": {
            "key": "public-extra-key",
            "api_key": "public-extra-api-key",
            "retained": "keep-api-server",
        },
    }
    yaml = YAML()
    config_path = data_dir / "config.yaml"
    with config_path.open("w", encoding="utf-8") as stream:
        yaml.dump(config, stream)

    result = _run_migration(data_dir)

    assert result.returncode == 0, result.stderr
    migrated = _yaml_load(config_path)
    shape = migrated
    for part in shape_path:
        shape = shape[part]
    assert "key" not in shape
    assert "api_key" not in shape
    assert shape["extra"] == {"retained": "keep-api-server"}


def test_migration_rejects_invalid_profile_state_before_writing_any_home(
    tmp_path: Path,
) -> None:
    data_dir = tmp_path / "data"
    root_env = _write_valid_env(data_dir)
    root_env.write_text(
        root_env.read_text(encoding="utf-8").replace(
            "WEIXIN_ALLOW_ALL_USERS=0", "WEIXIN_ALLOW_ALL_USERS=1"
        ),
        encoding="utf-8",
    )
    profile_dir = data_dir / "profiles" / "worker"
    profile_env = _write_valid_env(profile_dir)
    profile_config = profile_dir / "config.yaml"
    profile_config.write_text(
        "platforms:\n  weixin: scalar-is-invalid\n",
        encoding="utf-8",
    )
    before = {
        path: path.read_bytes() for path in (root_env, profile_env, profile_config)
    }

    result = _run_migration(data_dir)

    assert result.returncode != 0
    assert all(path.read_bytes() == contents for path, contents in before.items())


def test_migration_generates_env_for_identity_only_live_profile(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    _write_valid_env(data_dir)
    profile_dir = data_dir / "profiles" / "worker"
    profile_dir.mkdir(parents=True)
    (profile_dir / "state.db").write_bytes(b"identity")

    result = _run_migration(data_dir)

    assert result.returncode == 0, result.stderr
    profile_env = profile_dir / ".env"
    assert profile_env.is_file()
    assignments = _env_assignments(profile_env)
    for key in REQUIRED_CREDENTIALS:
        assert len(assignments[key]) == 1
    for key, value in POLICY_VALUES.items():
        assert assignments[key] == [value]


def test_migration_rejects_invalid_live_profile_path_before_writing_root(
    tmp_path: Path,
) -> None:
    data_dir = tmp_path / "data"
    root_env = _write_valid_env(data_dir)
    root_env.write_text(
        root_env.read_text(encoding="utf-8").replace(
            "WEIXIN_ALLOW_ALL_USERS=0", "WEIXIN_ALLOW_ALL_USERS=1"
        ),
        encoding="utf-8",
    )
    root_before = root_env.read_bytes()
    profile_dir = data_dir / "profiles" / "not.valid"
    profile_dir.mkdir(parents=True)
    (profile_dir / "state.db").write_bytes(b"identity")

    result = _run_migration(data_dir)

    assert result.returncode != 0
    assert root_env.read_bytes() == root_before


def test_migration_rejects_non_directory_profiles_path_before_writing_root(
    tmp_path: Path,
) -> None:
    data_dir = tmp_path / "data"
    root_env = _write_valid_env(data_dir)
    root_env.write_text(
        root_env.read_text(encoding="utf-8").replace(
            "WEIXIN_ALLOW_ALL_USERS=0", "WEIXIN_ALLOW_ALL_USERS=1"
        ),
        encoding="utf-8",
    )
    root_before = root_env.read_bytes()
    (data_dir / "profiles").write_text("not-a-directory\n", encoding="utf-8")

    result = _run_migration(data_dir)

    assert result.returncode != 0
    assert root_env.read_bytes() == root_before


@pytest.mark.platforms("posix")
@pytest.mark.parametrize("symlink_kind", ("profile", "env", "config"))
def test_migration_rejects_live_profile_symlinks_before_writing_root(
    tmp_path: Path,
    symlink_kind: str,
) -> None:
    data_dir = tmp_path / "data"
    root_env = _write_valid_env(data_dir)
    root_env.write_text(
        root_env.read_text(encoding="utf-8").replace(
            "WEIXIN_ALLOW_ALL_USERS=0", "WEIXIN_ALLOW_ALL_USERS=1"
        ),
        encoding="utf-8",
    )
    root_before = root_env.read_bytes()
    profiles_dir = data_dir / "profiles"
    profiles_dir.mkdir()
    external = tmp_path / "external"

    if symlink_kind == "profile":
        _write_valid_env(external)
        (profiles_dir / "worker").symlink_to(external, target_is_directory=True)
        outside_before = (external / ".env").read_bytes()
    else:
        profile_dir = profiles_dir / "worker"
        profile_dir.mkdir()
        if symlink_kind == "env":
            external.write_text(
                (data_dir / ".env").read_text(encoding="utf-8"),
                encoding="utf-8",
            )
            (profile_dir / ".env").symlink_to(external)
        else:
            _write_valid_env(profile_dir)
            external.write_text("weixin:\n  dm_policy: open\n", encoding="utf-8")
            (profile_dir / "config.yaml").symlink_to(external)
        outside_before = external.read_bytes()

    result = _run_migration(data_dir)

    assert result.returncode != 0
    assert root_env.read_bytes() == root_before
    if symlink_kind == "profile":
        assert (external / ".env").read_bytes() == outside_before
    else:
        assert external.read_bytes() == outside_before


def test_migration_ignores_tombstoned_profile_state(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    _write_valid_env(data_dir)
    profile_dir = data_dir / "profiles" / "deleted-worker"
    profile_env = _write_valid_env(profile_dir)
    profile_env.write_text(
        profile_env.read_text(encoding="utf-8").replace(
            "WEIXIN_ALLOW_ALL_USERS=0", "WEIXIN_ALLOW_ALL_USERS=1"
        ),
        encoding="utf-8",
    )
    tombstone_dir = data_dir / "profiles" / ".deleted"
    tombstone_dir.mkdir()
    (tombstone_dir / profile_dir.name).write_text("deleted\n", encoding="utf-8")
    before = profile_env.read_bytes()

    result = _run_migration(data_dir)

    assert result.returncode == 0, result.stderr
    assert profile_env.read_bytes() == before


def test_migration_rolls_back_every_home_if_atomic_commit_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    data_dir = tmp_path / "data"
    root_env = _write_valid_env(data_dir)
    root_env.write_text(
        root_env.read_text(encoding="utf-8").replace(
            "WEIXIN_ALLOW_ALL_USERS=0", "WEIXIN_ALLOW_ALL_USERS=1"
        ),
        encoding="utf-8",
    )
    root_config = data_dir / "config.yaml"
    root_config.write_text("allow_all_users: true\n", encoding="utf-8")
    profile_dir = data_dir / "profiles" / "worker"
    profile_env = _write_valid_env(profile_dir)
    profile_env.write_text(
        profile_env.read_text(encoding="utf-8").replace(
            "WEIXIN_ALLOW_ALL_USERS=0", "WEIXIN_ALLOW_ALL_USERS=1"
        ),
        encoding="utf-8",
    )
    profile_config = profile_dir / "config.yaml"
    profile_config.write_text(
        "weixin:\n  extra:\n    dm_policy: open\n",
        encoding="utf-8",
    )
    changed_paths = (root_env, root_config, profile_env, profile_config)
    before = {path: path.read_bytes() for path in changed_paths}
    migration = _migration_module()
    real_replace = migration.os.replace
    replace_count = 0

    def fail_third_replace(source, destination):
        nonlocal replace_count
        replace_count += 1
        if replace_count == 3:
            raise OSError("simulated third-file failure")
        real_replace(source, destination)

    monkeypatch.setattr(migration.os, "replace", fail_third_replace)

    with pytest.raises(migration.MigrationError):
        migration.migrate(data_dir)

    assert replace_count >= 4
    assert all(path.read_bytes() == contents for path, contents in before.items())
    assert not list(data_dir.rglob(".*.migration.*"))
