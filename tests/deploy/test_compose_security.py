from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
from collections.abc import Iterator, Mapping
from pathlib import Path

import pytest
from ruamel.yaml import YAML

ROOT = Path(__file__).resolve().parents[2]
COMPOSE_FILES = (
    "docker-compose.yml",
    "docker-compose.upstream.yml",
    "docker-compose.windows.yml",
)
REQUIRED_CREDENTIALS = (
    "API_SERVER_KEY",
    "HERMES_DASHBOARD_BASIC_AUTH_USERNAME",
    "HERMES_DASHBOARD_BASIC_AUTH_PASSWORD",
    "HERMES_DASHBOARD_BASIC_AUTH_SECRET",
)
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
    assert any(
        entry.get("path") == "./data/.env" and entry.get("required") is True
        for entry in env_files
    ), f"{name} must require data/.env"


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
    shutil.copy2(ROOT / "docker" / "hermes-env.example", docker_dir / "hermes-env.example")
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


def test_generator_preserves_existing_required_values_idempotently(
    generator_repo: Path,
) -> None:
    data_dir = generator_repo / "data"
    data_dir.mkdir()
    original = "\n".join(
        [
            "# keep this comment",
            f"{REQUIRED_CREDENTIALS[0]}=existing-api-key",
            "UNRELATED_SETTING=keep-exactly",
            *(f"{key}={value}" for key, value in OWNED_POLICY.items()),
            *(
                f"{key}=existing-{index}"
                for index, key in enumerate(REQUIRED_CREDENTIALS[1:], start=1)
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
    assert not any(values[key] in (result.stdout + result.stderr) for key in REQUIRED_CREDENTIALS)


def test_generator_rotate_replaces_only_owned_key_lines(generator_repo: Path) -> None:
    data_dir = generator_repo / "data"
    data_dir.mkdir()
    env_file = data_dir / ".env"
    original_lines = [
        "# retained comment",
        "UNRELATED_SETTING=keep-exactly",
        *(
            f"{key}=old-{index}"
            for index, key in enumerate(REQUIRED_CREDENTIALS)
        ),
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
                *(f"{key}=existing-{index}" for index, key in enumerate(REQUIRED_CREDENTIALS)),
                *(
                    f" export {key} = {value}"
                    for key, value in OWNED_POLICY.items()
                ),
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
