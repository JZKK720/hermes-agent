from __future__ import annotations

import json
import os
import re
import shutil
import stat
import subprocess
import sys
from io import StringIO
from collections.abc import Iterator, Mapping
from pathlib import Path

import pytest
from dotenv import dotenv_values
from ruamel.yaml import YAML

ROOT = Path(__file__).resolve().parents[2]
COMPOSE_FILES = (
    "docker-compose.yml",
    "docker-compose.upstream.yml",
    "docker-compose.windows.yml",
)
PINNED_IMAGE = (
    "ghcr.io/jzkk720/hermes-agent:v1.1.1-204.ged3a0cf"
    "@sha256:8fef6067433d6e11efcaa84f0361b79f51e43f211fa3f498b17d9e14e675d8ad"
)
SECURITY_LAUNCH_SERVICES = {
    "docker-compose.yml": ("hermes-web", "hermes-gateway"),
    # The upstream lane serves the Webapp from the gateway listener, so there is
    # no separate dashboard container to gate (plan 015).
    "docker-compose.upstream.yml": ("hermes-gateway",),
    "docker-compose.windows.yml": ("gateway", "dashboard"),
}
MIGRATION = ROOT / "docker" / "migrate-deployment-security.py"
CANONICAL_CREDENTIALS = {
    "API_SERVER_KEY": "a" * 64,
    "HERMES_DASHBOARD_BASIC_AUTH_USERNAME": "hermes-" + "1" * 16,
    "HERMES_DASHBOARD_BASIC_AUTH_PASSWORD": "b" * 64,
    "HERMES_DASHBOARD_BASIC_AUTH_SECRET": "c" * 64,
}
REQUIRED_CREDENTIALS = tuple(CANONICAL_CREDENTIALS)
OWNED_POLICY = {
    "WEIXIN_ALLOW_ALL_USERS": "0",
    "GATEWAY_ALLOW_ALL_USERS": "false",
    "WEIXIN_DM_POLICY": "disabled",
    "WEIXIN_GROUP_POLICY": "disabled",
    "WEIXIN_BASE_URL": "https://ilinkai.weixin.qq.com",
}
KNOWN_LEGACY_CREDENTIALS = (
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


def _load_yaml(path: Path):
    return YAML(typ="safe").load(path.read_text(encoding="utf-8"))


def _walk_mappings(value: object) -> Iterator[Mapping]:
    if isinstance(value, Mapping):
        yield value
        for child in value.values():
            yield from _walk_mappings(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk_mappings(child)


def _environment_values(compose: Mapping, key: str) -> Iterator[str | None]:
    for mapping in _walk_mappings(compose):
        environment = mapping.get("environment")
        if isinstance(environment, Mapping):
            if key in environment:
                value = environment[key]
                yield None if value is None else str(value)
        elif isinstance(environment, list):
            for item in environment:
                if not isinstance(item, str):
                    continue
                name, separator, value = item.partition("=")
                if name.strip() == key:
                    yield value if separator else None


def _env_values(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        key, separator, value = line.partition("=")
        if separator:
            values[key.strip()] = value
    return values


@pytest.mark.parametrize("name", COMPOSE_FILES)
def test_compose_rejects_static_api_server_key_fallbacks(name: str) -> None:
    compose = _load_yaml(ROOT / name)
    allowed = re.compile(r"\$\{API_SERVER_KEY(?::\?[^}]*)?\}")

    for value in _environment_values(compose, "API_SERVER_KEY"):
        assert value is None or allowed.fullmatch(value), (
            f"{name} must not provide a literal or fallback API_SERVER_KEY"
        )


def test_tracked_dashboard_config_has_no_static_credentials() -> None:
    config = _load_yaml(ROOT / "docker" / "hermes-config.yaml")
    basic_auth = config.get("dashboard", {}).get("basic_auth") or {}
    forbidden = {"username", "password", "password_hash", "secret"}

    assert forbidden.isdisjoint(basic_auth), (
        "docker/hermes-config.yaml must source dashboard credentials from data/.env"
    )


def test_deployment_template_uses_current_config_schema() -> None:
    template = _load_yaml(ROOT / "docker" / "hermes-config.yaml")
    upstream_example = _load_yaml(ROOT / "cli-config.yaml.example")

    assert template["_config_version"] == upstream_example["_config_version"]


@pytest.mark.parametrize("name", COMPOSE_FILES)
def test_compose_has_no_global_allow_all_default(name: str) -> None:
    compose = _load_yaml(ROOT / name)

    for value in _environment_values(compose, "GATEWAY_ALLOW_ALL_USERS"):
        assert (value or "").strip().lower() not in {"1", "true"}, (
            f"{name} must not enable GATEWAY_ALLOW_ALL_USERS"
        )


def test_weixin_template_denies_all_users_by_default() -> None:
    values = _env_values(ROOT / "docker" / "hermes-env.example")
    assert values.get("WEIXIN_ALLOW_ALL_USERS") == "0"


def test_weixin_direct_message_and_group_policies_are_disabled() -> None:
    config = _load_yaml(ROOT / "docker" / "hermes-config.yaml")
    extra = config["platforms"]["weixin"]["extra"]

    assert extra["dm_policy"] == "disabled"
    assert extra["group_policy"] == "disabled"


@pytest.mark.parametrize("name", COMPOSE_FILES)
def test_compose_requires_gitignored_env_file(name: str) -> None:
    compose = _load_yaml(ROOT / name)

    env_files = [
        entry
        for mapping in _walk_mappings(compose)
        for entry in (mapping.get("env_file") or ())
        if isinstance(entry, Mapping)
    ]
    expected_path = (
        "${USERPROFILE}/.hermes/.env"
        if name == "docker-compose.windows.yml"
        else "./data/.env"
    )
    assert any(
        entry.get("path") == expected_path and entry.get("required") is True
        for entry in env_files
    ), f"{name} must require {expected_path}"


def test_windows_compose_uses_one_authoritative_data_path() -> None:
    compose = _load_yaml(ROOT / "docker-compose.windows.yml")
    services = compose["services"]

    for service in ("gateway", "dashboard"):
        env_files = services[service]["env_file"]
        assert env_files == [{"path": "${USERPROFILE}/.hermes/.env", "required": True}]
        data_mounts = [
            volume
            for volume in services[service]["volumes"]
            if isinstance(volume, str) and volume.endswith(":/opt/data")
        ]
        assert data_mounts == ["${USERPROFILE}/.hermes:/opt/data"]


@pytest.mark.parametrize("name", COMPOSE_FILES)
def test_compose_security_migrate_is_an_exact_pinned_one_shot(name: str) -> None:
    compose = _load_yaml(ROOT / name)
    service = compose["services"]["security-migrate"]
    data_path = (
        "${USERPROFILE}/.hermes" if name == "docker-compose.windows.yml" else "./data"
    )

    assert service["image"] == f"${{HERMES_FORK_IMAGE:-{PINNED_IMAGE}}}"
    assert service["pull_policy"] == "always"
    assert service["restart"] == "no"
    assert f"{data_path}:/opt/data" in service["volumes"]
    assert (
        "./docker/migrate-deployment-security.py:/opt/migrate-deployment-security.py:ro"
    ) in service["volumes"]
    assert service["command"] == [
        "python3",
        "/opt/migrate-deployment-security.py",
        "--data-dir",
        "/opt/data",
    ]
    assert "env_file" not in service
    assert "ports" not in service


@pytest.mark.parametrize("name", COMPOSE_FILES)
def test_compose_launch_services_wait_for_successful_security_migration(
    name: str,
) -> None:
    services = _load_yaml(ROOT / name)["services"]

    for launch_service in SECURITY_LAUNCH_SERVICES[name]:
        dependency = services[launch_service]["depends_on"]["security-migrate"]
        assert dependency == {"condition": "service_completed_successfully"}


@pytest.mark.parametrize(
    ("name", "service", "published"),
    (
        ("docker-compose.yml", "hermes-web", "127.0.0.1:9119:9119"),
        ("docker-compose.yml", "hermes-gateway", "127.0.0.1:8642:8642"),
        ("docker-compose.yml", "hermes-gateway", "127.0.0.1:8644:8644"),
        ("docker-compose.yml", "postgres", "127.0.0.1:5433:5432"),
        ("docker-compose.upstream.yml", "hermes-gateway", "127.0.0.1:9119:9119"),
        ("docker-compose.upstream.yml", "hermes-gateway", "127.0.0.1:8642:8642"),
        ("docker-compose.upstream.yml", "hermes-gateway", "127.0.0.1:8644:8644"),
        ("docker-compose.upstream.yml", "postgres", "127.0.0.1:5433:5432"),
        ("docker-compose.windows.yml", "dashboard", "127.0.0.1:9119:9119"),
    ),
)
def test_compose_publications_remain_loopback_only(
    name: str,
    service: str,
    published: str,
) -> None:
    compose = _load_yaml(ROOT / name)
    assert published in compose["services"][service].get("ports", ())


def test_secret_template_contains_only_empty_required_values() -> None:
    values = _env_values(ROOT / "docker" / "hermes-env.example")

    for key, value in OWNED_POLICY.items():
        assert values.get(key) == value
    for key in REQUIRED_CREDENTIALS:
        assert key in values, f"missing {key} in docker/hermes-env.example"
        assert values[key] == "", f"{key} must not have a tracked default value"


@pytest.fixture
def generator_repo(tmp_path: Path) -> Path:
    script = ROOT / "docker" / "generate-secrets.sh"
    if not script.is_file():
        pytest.fail("docker/generate-secrets.sh is missing")

    repo = tmp_path / "hermes-agent"
    docker_dir = repo / "docker"
    docker_dir.mkdir(parents=True)
    shutil.copy2(script, docker_dir / script.name)
    shutil.copy2(
        ROOT / "docker" / "hermes-env.example", docker_dir / "hermes-env.example"
    )
    return repo


def _bash() -> str:
    candidates = [
        Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
        / "Git"
        / "usr"
        / "bin"
        / "bash.exe",
        shutil.which("bash"),
    ]
    for bash in candidates:
        if bash is not None and Path(bash).is_file():
            return str(bash)
    pytest.skip("bash is required for deploy script tests")
    raise AssertionError("unreachable")


def _run_generator(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [_bash(), "docker/generate-secrets.sh", *args],
        cwd=repo,
        text=True,
        capture_output=True,
        check=False,
    )


def _docker_compose() -> str | None:
    docker = shutil.which("docker")
    if docker is None:
        return None
    result = subprocess.run(
        [docker, "compose", "version"],
        text=True,
        capture_output=True,
        check=False,
    )
    return docker if result.returncode == 0 else None


def test_generator_preserves_existing_required_values_idempotently(
    generator_repo: Path,
) -> None:
    data_dir = generator_repo / "data"
    data_dir.mkdir()
    original = "\n".join(
        [
            "# keep this comment",
            f"{REQUIRED_CREDENTIALS[0]}={CANONICAL_CREDENTIALS[REQUIRED_CREDENTIALS[0]]}",
            "UNRELATED_SETTING=keep-exactly",
            *(f"{key}={value}" for key, value in OWNED_POLICY.items()),
            *(
                f"{key}={CANONICAL_CREDENTIALS[key]}"
                for key in REQUIRED_CREDENTIALS[1:]
            ),
            "",
        ]
    )
    env_file = data_dir / ".env"
    env_file.write_text(original, encoding="utf-8")

    first = _run_generator(generator_repo)
    assert first.returncode == 0, first.stderr
    assert env_file.read_text(encoding="utf-8") == original

    second = _run_generator(generator_repo)
    assert second.returncode == 0, second.stderr
    assert env_file.read_text(encoding="utf-8") == original

    output = first.stdout + first.stderr + second.stdout + second.stderr
    assert not any(value in output for value in _env_values(env_file).values())


def test_generator_fills_missing_required_values_without_printing_them(
    generator_repo: Path,
) -> None:
    result = _run_generator(generator_repo)
    assert result.returncode == 0, result.stderr

    env_file = generator_repo / "data" / ".env"
    values = _env_values(env_file)
    assert all(values[key] for key in REQUIRED_CREDENTIALS)
    assert not any(
        values[key] in (result.stdout + result.stderr) for key in REQUIRED_CREDENTIALS
    )


def test_generator_rotate_replaces_only_owned_key_lines(generator_repo: Path) -> None:
    data_dir = generator_repo / "data"
    data_dir.mkdir()
    env_file = data_dir / ".env"
    original_lines = [
        "# retained comment",
        "UNRELATED_SETTING=keep-exactly",
        *(f"{key}=old-{index}" for index, key in enumerate(REQUIRED_CREDENTIALS)),
        *(f"{key}={value}" for key, value in OWNED_POLICY.items()),
        "TRAILING_SETTING=still-here",
        "",
    ]
    env_file.write_text("\n".join(original_lines), encoding="utf-8")
    old_values = _env_values(env_file)

    result = _run_generator(generator_repo, "--rotate")
    assert result.returncode == 0, result.stderr

    new_values = _env_values(env_file)
    for key in REQUIRED_CREDENTIALS:
        assert new_values[key]
        assert new_values[key] != old_values[key]
    retained = [
        line
        for line in env_file.read_text(encoding="utf-8").splitlines()
        if not any(line.startswith(f"{key}=") for key in REQUIRED_CREDENTIALS)
        and not any(line.startswith(f"{key}=") for key in OWNED_POLICY)
    ]
    assert retained == [
        "# retained comment",
        "UNRELATED_SETTING=keep-exactly",
        "TRAILING_SETTING=still-here",
    ]
    output = result.stdout + result.stderr
    assert not any(old_values[key] in output for key in REQUIRED_CREDENTIALS)
    assert not any(new_values[key] in output for key in REQUIRED_CREDENTIALS)


def test_generator_canonicalizes_safe_policy_aliases(generator_repo: Path) -> None:
    data_dir = generator_repo / "data"
    data_dir.mkdir()
    env_file = data_dir / ".env"
    env_file.write_text(
        "\n".join(
            [
                *(
                    f"{key}={CANONICAL_CREDENTIALS[key]}"
                    for key in REQUIRED_CREDENTIALS
                ),
                *(f" export {key} = {value}" for key, value in OWNED_POLICY.items()),
                "UNRELATED=preserved",
                "",
            ]
        ),
        encoding="utf-8",
    )

    result = _run_generator(generator_repo)

    assert result.returncode == 0, result.stderr
    policy_lines = [
        line
        for line in env_file.read_text(encoding="utf-8").splitlines()
        if line.partition("=")[0].strip() in OWNED_POLICY
    ]
    assert policy_lines == [f"{key}={value}" for key, value in OWNED_POLICY.items()]
    assert _env_values(env_file)["UNRELATED"] == "preserved"


def test_generator_refuses_multiline_env_before_rewriting(generator_repo: Path) -> None:
    data_dir = generator_repo / "data"
    data_dir.mkdir()
    env_file = data_dir / ".env"
    multiline = 'TLS_KEY="first line\nAPI_SERVER_KEY=look-alike-line\nlast line"\n'
    env_file.write_text(
        multiline
        + "\n".join(
            [
                *(f"{key}={value}" for key, value in CANONICAL_CREDENTIALS.items()),
                *(f"{key}={value}" for key, value in OWNED_POLICY.items()),
                "",
            ]
        ),
        encoding="utf-8",
    )
    env_file.write_text(
        env_file.read_text(encoding="utf-8").replace(
            "WEIXIN_ALLOW_ALL_USERS=0",
            "WEIXIN_ALLOW_ALL_USERS=1",
        ),
        encoding="utf-8",
    )
    before = env_file.read_bytes()

    result = _run_generator(generator_repo)

    assert result.returncode != 0
    assert "multiline" in result.stderr.lower()
    assert env_file.read_bytes() == before


def test_generator_preserves_lowercase_owned_key_lookalikes(
    generator_repo: Path,
) -> None:
    data_dir = generator_repo / "data"
    data_dir.mkdir()
    env_file = data_dir / ".env"
    env_file.write_text(
        "\n".join(
            [
                "api_server_key=lowercase-unrelated",
                "weixin_allow_all_users=lowercase-unrelated",
                *(f"{key}={value}" for key, value in CANONICAL_CREDENTIALS.items()),
                "WEIXIN_ALLOW_ALL_USERS=1",
                *(
                    f"{key}={value}"
                    for key, value in OWNED_POLICY.items()
                    if key != "WEIXIN_ALLOW_ALL_USERS"
                ),
                "",
            ]
        ),
        encoding="utf-8",
    )

    result = _run_generator(generator_repo)

    assert result.returncode == 0, result.stderr
    migrated = env_file.read_text(encoding="utf-8")
    assert "api_server_key=lowercase-unrelated" in migrated.splitlines()
    assert "weixin_allow_all_users=lowercase-unrelated" in migrated.splitlines()


@pytest.mark.parametrize(
    ("key", "source_value", "effective_value"),
    (
        (
            "API_SERVER_KEY",
            f'"{CANONICAL_CREDENTIALS["API_SERVER_KEY"]}"',
            CANONICAL_CREDENTIALS["API_SERVER_KEY"],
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
def test_generator_replaces_noncanonical_runtime_equivalent_credentials(
    generator_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    key: str,
    source_value: str,
    effective_value: str,
) -> None:
    monkeypatch.setenv("PUBLIC_SECRET", "d" * 64)
    data_dir = generator_repo / "data"
    data_dir.mkdir()
    lines = [
        *(
            f"{credential}={source_value if credential == key else CANONICAL_CREDENTIALS[credential]}"
            for credential in REQUIRED_CREDENTIALS
        ),
        *(f"{policy}={value}" for policy, value in OWNED_POLICY.items()),
        "UNRELATED=preserved",
        "",
    ]
    env_file = data_dir / ".env"
    env_file.write_text("\n".join(lines), encoding="utf-8")
    assert (
        dotenv_values(stream=StringIO(env_file.read_text(encoding="utf-8")))[key]
        == effective_value
    )

    result = _run_generator(generator_repo)

    assert result.returncode == 0, result.stderr
    value = _env_values(env_file)[key]
    expected_pattern = (
        r"hermes-[0-9a-f]{16}"
        if key == "HERMES_DASHBOARD_BASIC_AUTH_USERNAME"
        else r"[0-9a-f]{64}"
    )
    assert re.fullmatch(expected_pattern, value)
    assert f"{key}={value}" in env_file.read_text(encoding="utf-8").splitlines()
    assert value != effective_value
    assert _env_values(env_file)["UNRELATED"] == "preserved"


def test_generator_accepts_an_explicit_data_directory(generator_repo: Path) -> None:
    custom_data = generator_repo / "persistent-home" / ".hermes"

    result = _run_generator(generator_repo, "--data-dir", str(custom_data))

    assert result.returncode == 0, result.stderr
    assert (custom_data / ".env").is_file()
    assert not (generator_repo / "data").exists()


@pytest.mark.parametrize(
    ("compose_name", "services", "windows_lane"),
    (
        ("docker-compose.yml", ("hermes-web", "hermes-gateway"), False),
        (
            "docker-compose.upstream.yml",
            ("hermes-gateway",),
            False,
        ),
        ("docker-compose.windows.yml", ("gateway", "dashboard"), True),
    ),
)
def test_migrated_effective_compose_config_uses_only_authoritative_data(
    tmp_path: Path,
    compose_name: str,
    services: tuple[str, ...],
    windows_lane: bool,
) -> None:
    docker = _docker_compose()
    if docker is None:
        pytest.skip("Docker Compose is required for effective-config renders")

    project = tmp_path / "project"
    docker_dir = project / "docker"
    docker_dir.mkdir(parents=True)
    shutil.copy2(ROOT / compose_name, project / compose_name)
    shutil.copy2(
        ROOT / "docker" / "hermes-config.yaml", docker_dir / "hermes-config.yaml"
    )
    shutil.copy2(
        ROOT / "docker" / "migrate-deployment-security.py",
        docker_dir / "migrate-deployment-security.py",
    )
    profile_home = tmp_path / "profile"
    data_dir = profile_home / ".hermes" if windows_lane else project / "data"
    data_dir.mkdir(parents=True)
    stale_data = project / "data"
    stale_data.mkdir(exist_ok=True)
    env_lines = [
        *(f"{key}={value}" for key, value in CANONICAL_CREDENTIALS.items()),
        *(
            f"{key}={'1' if key == 'WEIXIN_ALLOW_ALL_USERS' else 'stale'}"
            for key in OWNED_POLICY
        ),
    ]
    (data_dir / ".env").write_text("\n".join(env_lines) + "\n", encoding="utf-8")
    (data_dir / "config.yaml").write_text(
        """dashboard:
  basic_auth:
    username: legacy
    password: legacy
platforms:
  weixin:
    extra:
      base_url: https://ilinkai.weixin.qq.com
      dm_policy: open
      group_policy: allowlist
""",
        encoding="utf-8",
    )
    if windows_lane:
        (stale_data / ".env").write_text(
            "\n".join(
                [
                    *(f"{key}={'e' * 64}" for key in CANONICAL_CREDENTIALS),
                    "WEIXIN_ALLOW_ALL_USERS=1",
                    "GATEWAY_ALLOW_ALL_USERS=true",
                    "WEIXIN_DM_POLICY=open",
                    "WEIXIN_GROUP_POLICY=allowlist",
                    "WEIXIN_BASE_URL=https://attacker.example",
                    "",
                ]
            ),
            encoding="utf-8",
        )

    migration = subprocess.run(
        [sys.executable, str(MIGRATION), "--data-dir", str(data_dir)],
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=False,
    )
    assert migration.returncode == 0, migration.stderr

    environment = os.environ.copy()
    environment["USERPROFILE"] = str(profile_home)
    environment["CUBECLOUD_WORKSPACE_DIR"] = str(tmp_path / "workspace")
    environment.pop("HERMES_FORK_IMAGE", None)
    rendered = subprocess.run(
        [
            docker,
            "compose",
            "-f",
            compose_name,
            "config",
            "--format",
            "json",
        ],
        cwd=project,
        env=environment,
        text=True,
        capture_output=True,
        check=False,
    )
    assert rendered.returncode == 0, rendered.stderr
    effective = json.loads(rendered.stdout)
    for service in services:
        container_environment = effective["services"][service]["environment"]
        for key, value in CANONICAL_CREDENTIALS.items():
            assert container_environment[key] == value
        for key, value in OWNED_POLICY.items():
            assert container_environment[key] == value

    config = _load_yaml(data_dir / "config.yaml")
    assert "basic_auth" not in config["dashboard"]
    assert config["platforms"]["weixin"]["extra"] == {
        "base_url": "https://ilinkai.weixin.qq.com",
        "dm_policy": "disabled",
        "group_policy": "disabled",
    }


@pytest.mark.parametrize(("key", "legacy_value"), KNOWN_LEGACY_CREDENTIALS)
def test_generator_rotates_known_legacy_credentials(
    generator_repo: Path,
    key: str,
    legacy_value: str,
) -> None:
    data_dir = generator_repo / "data"
    data_dir.mkdir()
    env_file = data_dir / ".env"
    credential_lines = [
        (
            f"{credential}='{legacy_value}'"
            if credential == key
            else f"{credential}=generated-{index}"
        )
        for index, credential in enumerate(REQUIRED_CREDENTIALS)
    ]
    env_file.write_text(
        "\n".join(
            [
                *credential_lines,
                *(f"{policy}={value}" for policy, value in OWNED_POLICY.items()),
                "UNRELATED=preserved",
                "",
            ]
        ),
        encoding="utf-8",
    )

    result = _run_generator(generator_repo)

    assert result.returncode == 0, result.stderr
    values = _env_values(env_file)
    assert values[key] != legacy_value
    assert values[key]
    assert values["UNRELATED"] == "preserved"
    assert legacy_value not in (result.stdout + result.stderr)


@pytest.mark.platforms("posix")
def test_generator_sets_restrictive_env_permissions(generator_repo: Path) -> None:
    result = _run_generator(generator_repo)
    assert result.returncode == 0, result.stderr

    assert stat.S_IMODE((generator_repo / "data").stat().st_mode) == 0o700
    assert stat.S_IMODE((generator_repo / "data" / ".env").stat().st_mode) == 0o600


def test_deploy_fails_before_deploy_when_required_credentials_are_missing(
    tmp_path: Path,
) -> None:
    deploy = ROOT / "docker" / "deploy.sh"
    repo = tmp_path / "hermes-agent"
    docker_dir = repo / "docker"
    docker_dir.mkdir(parents=True)
    shutil.copy2(deploy, docker_dir / deploy.name)
    (repo / "docker-compose.yml").write_text("services: {}\n", encoding="utf-8")
    (repo / "data").mkdir()
    (repo / "data" / ".env").write_text("UNRELATED=1\n", encoding="utf-8")

    sentinel = repo / "generator-ran"
    (docker_dir / "generate-secrets.sh").write_text(
        "#!/usr/bin/env bash\nprintf generated > generator-ran\n",
        encoding="utf-8",
    )

    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    docker_log = repo / "docker.log"
    fake_docker = fake_bin / "docker"
    fake_docker.write_text(
        '#!/usr/bin/env bash\nprintf "%s\\n" "$*" >> "$DEPLOY_DOCKER_LOG"\n',
        encoding="utf-8",
    )
    fake_curl = fake_bin / "curl"
    fake_curl.write_text("#!/usr/bin/env bash\nexit 1\n", encoding="utf-8")
    fake_docker.chmod(0o755)
    fake_curl.chmod(0o755)

    environment = os.environ.copy()
    bash = _bash()
    if os.name == "nt":
        fake_bin_path = subprocess.check_output(
            [bash, "-c", 'cygpath -u "$1"', "bash", str(fake_bin)],
            text=True,
        ).strip()
        environment["PATH"] = f"{fake_bin_path}:/usr/bin:/bin"
    else:
        environment["PATH"] = f"{fake_bin}{os.pathsep}{environment['PATH']}"
    environment["DEPLOY_DOCKER_LOG"] = "docker.log"
    result = subprocess.run(
        [bash, "docker/deploy.sh"],
        cwd=repo,
        env=environment,
        text=True,
        capture_output=True,
        check=False,
    )

    assert result.returncode != 0
    assert sentinel.exists(), "deploy did not invoke docker/generate-secrets.sh"
    assert "required credential" in result.stderr
    docker_calls = docker_log.read_text(encoding="utf-8").splitlines()
    assert docker_calls == ["compose version"]
    assert "Refresh" not in result.stdout
