from __future__ import annotations

import os
import json
import re
import shutil
import subprocess
import sys
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
PINNED_IMAGE = (
    "ghcr.io/jzkk720/hermes-agent:v1.1.1-198.g27e49c3"
    "@sha256:5b0c60efd8af3a0ed69c2523d49e71abebe5e078220c8c83bb439bfb8f7d3b15"
)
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


def _powershell() -> str:
    for name in ("pwsh", "powershell"):
        executable = shutil.which(name)
        if executable:
            return executable
    pytest.skip("PowerShell is required for this test")
    raise AssertionError("unreachable")


def _run_shell_generator(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [_bash(), "docker/generate-secrets.sh", *args],
        cwd=repo,
        text=True,
        capture_output=True,
        check=False,
    )


@pytest.fixture
def generator_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "hermes-agent"
    docker_dir = repo / "docker"
    docker_dir.mkdir(parents=True)
    shutil.copy2(
        ROOT / "docker" / "generate-secrets.sh", docker_dir / "generate-secrets.sh"
    )
    shutil.copy2(
        ROOT / "docker" / "hermes-env.example", docker_dir / "hermes-env.example"
    )
    return repo


def _write_credential_env(path: Path) -> None:
    path.write_text(
        "\n".join(
            [
                "# retained comment",
                "WEIXIN_ALLOW_ALL_USERS=1",
                "UNRELATED_SETTING=keep-exactly",
                *(
                    f"{key}={CANONICAL_CREDENTIALS[key]}"
                    for key in REQUIRED_CREDENTIALS
                ),
                "GATEWAY_ALLOW_ALL_USERS=true",
                "WEIXIN_DM_POLICY=open",
                "WEIXIN_GROUP_POLICY=allowlist",
                "WEIXIN_BASE_URL=https://ilinkai.wechat.com",
                "TRAILING_SETTING=still-here",
                "",
            ]
        ),
        encoding="utf-8",
    )


def test_shell_generator_migrates_allow_all_policy_idempotently(
    generator_repo: Path,
) -> None:
    data_dir = generator_repo / "data"
    data_dir.mkdir()
    env_file = data_dir / ".env"
    _write_credential_env(env_file)
    before_credentials = _env_values(env_file)

    first = _run_shell_generator(generator_repo)
    assert first.returncode == 0, first.stderr

    values = _env_values(env_file)
    for key, value in OWNED_POLICY.items():
        assert values[key] == value
    assert all(values[key] == before_credentials[key] for key in REQUIRED_CREDENTIALS)
    assert [
        line
        for line in env_file.read_text(encoding="utf-8").splitlines()
        if not any(line.startswith(f"{key}=") for key in OWNED_POLICY)
        and not any(line.startswith(f"{key}=") for key in REQUIRED_CREDENTIALS)
    ] == [
        "# retained comment",
        "UNRELATED_SETTING=keep-exactly",
        "TRAILING_SETTING=still-here",
    ]

    migrated = env_file.read_bytes()
    second = _run_shell_generator(generator_repo)
    assert second.returncode == 0, second.stderr
    assert env_file.read_bytes() == migrated


def test_shell_generator_rotate_changes_only_four_credentials(
    generator_repo: Path,
) -> None:
    data_dir = generator_repo / "data"
    data_dir.mkdir()
    env_file = data_dir / ".env"
    _write_credential_env(env_file)
    old_values = _env_values(env_file)

    result = _run_shell_generator(generator_repo, "--rotate")
    assert result.returncode == 0, result.stderr

    values = _env_values(env_file)
    for key, value in OWNED_POLICY.items():
        assert values[key] == value
    assert all(
        values[key] and values[key] != old_values[key] for key in REQUIRED_CREDENTIALS
    )
    output = result.stdout + result.stderr
    assert not any(value in output for value in values.values() if value)


@pytest.mark.platforms("windows")
def test_powershell_generator_migrates_policy_and_rotates_only_credentials(
    tmp_path: Path,
) -> None:
    generator = ROOT / "docker" / "generate-secrets.ps1"
    if not generator.is_file():
        pytest.fail("docker/generate-secrets.ps1 is missing")

    repo = tmp_path / "hermes-agent"
    docker_dir = repo / "docker"
    docker_dir.mkdir(parents=True)
    shutil.copy2(generator, docker_dir / generator.name)
    shutil.copy2(
        ROOT / "docker" / "hermes-env.example", docker_dir / "hermes-env.example"
    )
    data_dir = repo / "data"
    data_dir.mkdir()
    env_file = data_dir / ".env"
    _write_credential_env(env_file)

    command = [
        _powershell(),
        "-NoProfile",
        "-NonInteractive",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        "docker/generate-secrets.ps1",
    ]
    first = subprocess.run(
        command,
        cwd=repo,
        text=True,
        capture_output=True,
        check=False,
    )
    assert first.returncode == 0, first.stderr
    migrated_values = _env_values(env_file)
    for key, value in OWNED_POLICY.items():
        assert migrated_values[key] == value
    assert (
        env_file.read_text(encoding="utf-8").count("UNRELATED_SETTING=keep-exactly")
        == 1
    )

    migrated_bytes = env_file.read_bytes()
    second = subprocess.run(
        command,
        cwd=repo,
        text=True,
        capture_output=True,
        check=False,
    )
    assert second.returncode == 0, second.stderr
    assert env_file.read_bytes() == migrated_bytes

    rotated = subprocess.run(
        [*command, "--Rotate"],
        cwd=repo,
        text=True,
        capture_output=True,
        check=False,
    )
    assert rotated.returncode == 0, rotated.stderr
    rotated_values = _env_values(env_file)
    for key, value in OWNED_POLICY.items():
        assert rotated_values[key] == value
    assert all(
        rotated_values[key] != migrated_values[key] for key in REQUIRED_CREDENTIALS
    )
    output = (
        first.stdout
        + first.stderr
        + second.stdout
        + second.stderr
        + rotated.stdout
        + rotated.stderr
    )
    assert not any(rotated_values[key] in output for key in REQUIRED_CREDENTIALS)


@pytest.mark.platforms("windows")
def test_powershell_generator_refuses_multiline_before_rewrite(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "hermes-agent"
    docker_dir = repo / "docker"
    docker_dir.mkdir(parents=True)
    shutil.copy2(ROOT / "docker" / "generate-secrets.ps1", docker_dir)
    shutil.copy2(ROOT / "docker" / "hermes-env.example", docker_dir)
    data_dir = repo / "data"
    data_dir.mkdir()
    env_file = data_dir / ".env"
    _write_credential_env(env_file)
    env_file.write_text(
        'TLS_KEY="first line\nAPI_SERVER_KEY=look-alike\nlast line"\n'
        + env_file.read_text(encoding="utf-8").replace(
            "WEIXIN_ALLOW_ALL_USERS=1",
            "WEIXIN_ALLOW_ALL_USERS=0",
        ),
        encoding="utf-8",
    )
    env_file.write_text(
        env_file.read_text(encoding="utf-8").replace(
            "GATEWAY_ALLOW_ALL_USERS=true",
            "GATEWAY_ALLOW_ALL_USERS=1",
        ),
        encoding="utf-8",
    )
    before = env_file.read_bytes()

    result = subprocess.run(
        [
            _powershell(),
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            "docker/generate-secrets.ps1",
        ],
        cwd=repo,
        text=True,
        capture_output=True,
        check=False,
    )

    assert result.returncode != 0
    assert "multiline" in result.stderr.lower()
    assert env_file.read_bytes() == before


@pytest.mark.platforms("windows")
def test_powershell_generator_preserves_lowercase_owned_key_lookalikes(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "hermes-agent"
    docker_dir = repo / "docker"
    docker_dir.mkdir(parents=True)
    shutil.copy2(ROOT / "docker" / "generate-secrets.ps1", docker_dir)
    shutil.copy2(ROOT / "docker" / "hermes-env.example", docker_dir)
    data_dir = repo / "data"
    data_dir.mkdir()
    env_file = data_dir / ".env"
    _write_credential_env(env_file)
    env_file.write_text(
        "api_server_key=lowercase-unrelated\n"
        "weixin_allow_all_users=lowercase-unrelated\n"
        + env_file.read_text(encoding="utf-8"),
        encoding="utf-8",
    )

    result = subprocess.run(
        [
            _powershell(),
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            "docker/generate-secrets.ps1",
        ],
        cwd=repo,
        text=True,
        capture_output=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert (
        "api_server_key=lowercase-unrelated"
        in env_file.read_text(encoding="utf-8").splitlines()
    )
    assert (
        "weixin_allow_all_users=lowercase-unrelated"
        in env_file.read_text(encoding="utf-8").splitlines()
    )


@pytest.mark.platforms("windows")
@pytest.mark.parametrize(
    ("key", "source_value"),
    (
        ("API_SERVER_KEY", f'"{"a" * 64}"'),
        ("HERMES_DASHBOARD_BASIC_AUTH_USERNAME", "hermes # old"),
        ("HERMES_DASHBOARD_BASIC_AUTH_PASSWORD", r'"line\nbreak"'),
        ("HERMES_DASHBOARD_BASIC_AUTH_SECRET", "${PUBLIC_SECRET}"),
    ),
)
def test_powershell_generator_canonicalizes_explicit_data_directory(
    tmp_path: Path,
    key: str,
    source_value: str,
) -> None:
    repo = tmp_path / "hermes-agent"
    docker_dir = repo / "docker"
    docker_dir.mkdir(parents=True)
    shutil.copy2(
        ROOT / "docker" / "generate-secrets.ps1",
        docker_dir / "generate-secrets.ps1",
    )
    shutil.copy2(
        ROOT / "docker" / "hermes-env.example",
        docker_dir / "hermes-env.example",
    )
    data_dir = tmp_path / "profile-home" / ".hermes"
    data_dir.mkdir(parents=True)
    env_file = data_dir / ".env"
    env_file.write_text(
        "\n".join(
            [
                *(
                    f"{credential}={source_value if credential == key else CANONICAL_CREDENTIALS[credential]}"
                    for credential in REQUIRED_CREDENTIALS
                ),
                *(f"{policy}={value}" for policy, value in OWNED_POLICY.items()),
                "",
            ]
        ),
        encoding="utf-8",
    )
    environment = os.environ.copy()
    environment["PUBLIC_SECRET"] = "d" * 64

    result = subprocess.run(
        [
            _powershell(),
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            "docker/generate-secrets.ps1",
            "-DataDir",
            str(data_dir),
        ],
        cwd=repo,
        env=environment,
        text=True,
        capture_output=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    values = _env_values(env_file)
    expected_pattern = (
        r"hermes-[0-9a-f]{16}"
        if key == "HERMES_DASHBOARD_BASIC_AUTH_USERNAME"
        else r"[0-9a-f]{64}"
    )
    assert re.fullmatch(expected_pattern, values[key])
    assert f"{key}={values[key]}" in env_file.read_text(encoding="utf-8").splitlines()
    assert not (repo / "data").exists()


@pytest.mark.platforms("windows")
@pytest.mark.parametrize(("key", "legacy_value"), KNOWN_LEGACY_CREDENTIALS)
def test_powershell_generator_rotates_known_legacy_credentials(
    tmp_path: Path,
    key: str,
    legacy_value: str,
) -> None:
    repo = tmp_path / "hermes-agent"
    docker_dir = repo / "docker"
    docker_dir.mkdir(parents=True)
    shutil.copy2(
        ROOT / "docker" / "generate-secrets.ps1",
        docker_dir / "generate-secrets.ps1",
    )
    shutil.copy2(
        ROOT / "docker" / "hermes-env.example",
        docker_dir / "hermes-env.example",
    )
    data_dir = repo / "data"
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

    result = subprocess.run(
        [
            _powershell(),
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            "docker/generate-secrets.ps1",
        ],
        cwd=repo,
        text=True,
        capture_output=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    values = _env_values(env_file)
    assert values[key] and values[key] != legacy_value
    assert values["UNRELATED"] == "preserved"
    assert legacy_value not in (result.stdout + result.stderr)


def _posix_deploy_environment(tmp_path: Path, repo: Path) -> dict[str, str]:
    environment = os.environ.copy()
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    fake_docker = fake_bin / "docker"
    fake_docker.write_text(
        """#!/usr/bin/env bash
if [ "${1:-}" = "compose" ] && [ "${2:-}" = "version" ]; then
    printf 'version\\n' >> "$DEPLOY_EVENT_LOG"
elif [ "${1:-}" = "compose" ]; then
    case " $* " in
        *" run "*)
            printf 'migration\\n' >> "$DEPLOY_EVENT_LOG"
            printf '%s\\n' "$@" > "$DEPLOY_MIGRATION_ARGS_LOG"
            printf '%s' "${HERMES_FORK_IMAGE-__unset__}" > "$DEPLOY_FORK_IMAGE_LOG"
            ;;
        *" up "*) printf 'up\\n' >> "$DEPLOY_EVENT_LOG" ;;
    esac
fi
""",
        encoding="utf-8",
    )
    fake_curl = fake_bin / "curl"
    fake_curl.write_text("#!/usr/bin/env bash\nexit 1\n", encoding="utf-8")
    fake_docker.chmod(0o755)
    fake_curl.chmod(0o755)

    bash = _bash()
    if os.name == "nt":
        fake_bin_path = subprocess.check_output(
            [bash, "-c", 'cygpath -u "$1"', "bash", str(fake_bin)],
            text=True,
        ).strip()
        environment["PATH"] = f"{fake_bin_path}:/usr/bin:/bin"
        event_log = subprocess.check_output(
            [bash, "-c", 'cygpath -u "$1"', "bash", str(repo / "events.log")],
            text=True,
        ).strip()
    else:
        environment["PATH"] = f"{fake_bin}{os.pathsep}{environment['PATH']}"
        event_log = str(repo / "events.log")
    environment["DEPLOY_EVENT_LOG"] = event_log
    environment["DEPLOY_MIGRATION_ARGS_LOG"] = str(repo / "migration-args.log")
    environment["DEPLOY_FORK_IMAGE_LOG"] = str(repo / "fork-image.log")
    environment["HERMES_FORK_IMAGE"] = "ghcr.io/untrusted/not-the-pinned-image"
    return environment


@pytest.mark.parametrize("config_exists", (False, True))
def test_shell_deploy_runs_security_migration_before_compose(
    tmp_path: Path,
    config_exists: bool,
) -> None:
    repo = tmp_path / "hermes-agent"
    docker_dir = repo / "docker"
    docker_dir.mkdir(parents=True)
    shutil.copy2(ROOT / "docker" / "deploy.sh", docker_dir / "deploy.sh")
    shutil.copy2(
        ROOT / "docker" / "migrate-deployment-security.py",
        docker_dir / "migrate-deployment-security.py",
    )
    (docker_dir / "generate-secrets.sh").write_text(
        """#!/usr/bin/env bash
mkdir -p data
cat > data/.env <<'EOF'
API_SERVER_KEY=aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa
HERMES_DASHBOARD_BASIC_AUTH_USERNAME=hermes-1111111111111111
HERMES_DASHBOARD_BASIC_AUTH_PASSWORD=bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb
HERMES_DASHBOARD_BASIC_AUTH_SECRET=cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc
WEIXIN_ALLOW_ALL_USERS=0
GATEWAY_ALLOW_ALL_USERS=false
WEIXIN_DM_POLICY=disabled
WEIXIN_GROUP_POLICY=disabled
WEIXIN_BASE_URL=https://ilinkai.weixin.qq.com
EOF
printf 'generator\\n' >> "$DEPLOY_EVENT_LOG"
""",
        encoding="utf-8",
    )
    (repo / "docker-compose.yml").write_text("services: {}\n", encoding="utf-8")
    if config_exists:
        data_dir = repo / "data"
        data_dir.mkdir()
        (data_dir / "config.yaml").write_text(
            """dashboard:
  basic_auth:
    username: legacy
platforms:
  weixin:
    extra:
      base_url: https://ilinkai.weixin.qq.com
      dm_policy: open
      group_policy: allowlist
""",
            encoding="utf-8",
        )

    result = subprocess.run(
        [_bash(), "docker/deploy.sh"],
        cwd=repo,
        env=_posix_deploy_environment(tmp_path, repo),
        text=True,
        capture_output=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert (repo / "events.log").read_text(encoding="utf-8").splitlines() == [
        "version",
        "generator",
        "migration",
        "up",
    ]
    migration_args = (
        (repo / "migration-args.log").read_text(encoding="utf-8").splitlines()
    )
    assert "--no-deps" in migration_args
    assert "--no-TTY" in migration_args
    assert "hermes-gateway" in migration_args
    assert "/opt/migrate-deployment-security.py" in migration_args
    volume_index = migration_args.index("--volume")
    assert migration_args[volume_index + 1].endswith(
        "/docker/migrate-deployment-security.py:/opt/migrate-deployment-security.py:ro"
    )
    assert (repo / "fork-image.log").read_text(encoding="utf-8") in ("", "__unset__")


def test_shell_deploy_rejects_noncanonical_runtime_equivalent_credential(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "hermes-agent"
    docker_dir = repo / "docker"
    docker_dir.mkdir(parents=True)
    shutil.copy2(ROOT / "docker" / "deploy.sh", docker_dir / "deploy.sh")
    shutil.copy2(
        ROOT / "docker" / "migrate-deployment-security.py",
        docker_dir / "migrate-deployment-security.py",
    )
    (repo / "docker-compose.yml").write_text("services: {}\n", encoding="utf-8")
    (docker_dir / "generate-secrets.sh").write_text(
        """#!/usr/bin/env bash
mkdir -p data
cat > data/.env <<'EOF'
API_SERVER_KEY="aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
HERMES_DASHBOARD_BASIC_AUTH_USERNAME=hermes-1111111111111111
HERMES_DASHBOARD_BASIC_AUTH_PASSWORD=bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb
HERMES_DASHBOARD_BASIC_AUTH_SECRET=cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc
WEIXIN_ALLOW_ALL_USERS=0
GATEWAY_ALLOW_ALL_USERS=false
WEIXIN_DM_POLICY=disabled
WEIXIN_GROUP_POLICY=disabled
WEIXIN_BASE_URL=https://ilinkai.weixin.qq.com
EOF
""",
        encoding="utf-8",
    )

    environment = _posix_deploy_environment(tmp_path, repo)
    result = subprocess.run(
        [_bash(), "docker/deploy.sh"],
        cwd=repo,
        env=environment,
        text=True,
        capture_output=True,
        check=False,
    )

    assert result.returncode != 0
    assert "required credential API_SERVER_KEY" in result.stderr
    assert (repo / "events.log").read_text(encoding="utf-8").splitlines() == [
        "version",
    ]


class _QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, _format: str, *_args: object) -> None:
        return


@pytest.mark.platforms("windows")
def test_powershell_noclone_refresh_downloads_and_migrates_before_compose(
    tmp_path: Path,
) -> None:
    site = tmp_path / "site"
    site_docker = site / "docker"
    site_docker.mkdir(parents=True)
    (site / "docker-compose.windows.yml").write_text(
        "# downloaded current compose\nservices: {}\n",
        encoding="utf-8",
    )
    (site_docker / "hermes-config.yaml").write_text(
        "dashboard: {}\n",
        encoding="utf-8",
    )
    (site_docker / "hermes-env.example").write_text(
        "WEIXIN_ALLOW_ALL_USERS=0\n",
        encoding="utf-8",
    )
    (site_docker / "migrate-deployment-security.py").write_text(
        "print('downloaded migration')\n",
        encoding="utf-8",
    )
    (site_docker / "generate-secrets.ps1").write_text(
        """param([string]$DataDir, [switch]$Rotate)
New-Item -ItemType Directory -Force -Path $DataDir | Out-Null
@(
    'API_SERVER_KEY=aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa'
    'HERMES_DASHBOARD_BASIC_AUTH_USERNAME=hermes-1111111111111111'
    'HERMES_DASHBOARD_BASIC_AUTH_PASSWORD=bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb'
    'HERMES_DASHBOARD_BASIC_AUTH_SECRET=cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc'
    'WEIXIN_ALLOW_ALL_USERS=0'
    'GATEWAY_ALLOW_ALL_USERS=false'
    'WEIXIN_DM_POLICY=disabled'
    'WEIXIN_GROUP_POLICY=disabled'
    'WEIXIN_BASE_URL=https://ilinkai.weixin.qq.com'
) | Set-Content -Encoding ASCII (Join-Path $DataDir '.env')
Add-Content -LiteralPath $env:DEPLOY_EVENT_LOG -Value 'generator'
Set-Content -LiteralPath $env:DEPLOY_DATA_DIR_LOG -Value $DataDir
$env:DEPLOY_GENERATOR_MARKER = 'leaked-from-parent'
""",
        encoding="utf-8",
    )

    install = tmp_path / "install"
    (install / "docker").mkdir(parents=True)
    (install / "data").mkdir()
    (install / "docker-compose.windows.yml").write_text(
        "# stale compose\n",
        encoding="utf-8",
    )
    (install / "data" / "config.yaml").write_text(
        "dashboard: {}\nplatforms: {}\n",
        encoding="utf-8",
    )

    fake_docker_dir = tmp_path / "fake-bin"
    fake_docker_dir.mkdir()
    fake_docker_runner = fake_docker_dir / "fake_docker.py"
    fake_docker_runner.write_text(
        """import json
import os
import sys
from pathlib import Path

args = sys.argv[1:]
event = None
if args[:2] == ['compose', 'version']:
    event = 'version'
elif args[:1] == ['compose'] and len(args) > 3:
    if args[3] == 'run':
        event = 'migration'
        Path(os.environ['DEPLOY_MIGRATION_ARGS_LOG']).write_text(json.dumps(args), encoding='utf-8')
        Path(os.environ['DEPLOY_GENERATOR_MARKER_LOG']).write_text(
            os.environ.get('DEPLOY_GENERATOR_MARKER', ''), encoding='utf-8')
        Path(os.environ['DEPLOY_FORK_IMAGE_LOG']).write_text(
            os.environ.get('HERMES_FORK_IMAGE', '__unset__'), encoding='utf-8')
    elif args[3] == 'up':
        event = 'up'
        Path(os.environ['DEPLOY_RESTORED_FORK_IMAGE_LOG']).write_text(
            os.environ.get('HERMES_FORK_IMAGE', '__unset__'), encoding='utf-8')
if event:
    with open(os.environ['DEPLOY_EVENT_LOG'], 'a', encoding='utf-8') as stream:
        stream.write(event + '\\n')
""",
        encoding="utf-8",
    )
    (fake_docker_dir / "docker.cmd").write_text(
        '@"%DEPLOY_PYTHON%" "%DEPLOY_FAKE_DOCKER%" %*\r\n',
        encoding="utf-8",
    )

    handler = partial(_QuietHandler, directory=str(site))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()
    base_url = f"http://127.0.0.1:{server.server_port}"
    try:
        event_log = tmp_path / "events.log"
        migration_log = tmp_path / "migration-args.json"
        generator_marker_log = tmp_path / "generator-marker.txt"
        fork_image_log = tmp_path / "fork-image.txt"
        restored_fork_image_log = tmp_path / "restored-fork-image.txt"
        data_dir_log = tmp_path / "data-dir.txt"
        user_profile = tmp_path / "user-home"
        windows_data = user_profile / ".hermes"
        windows_data.mkdir(parents=True)
        (windows_data / "existing-state").write_text("preserved\n", encoding="utf-8")
        environment = os.environ.copy()
        environment["PATH"] = f"{fake_docker_dir}{os.pathsep}{environment['PATH']}"
        environment["DEPLOY_EVENT_LOG"] = str(event_log)
        environment["DEPLOY_MIGRATION_ARGS_LOG"] = str(migration_log)
        environment["DEPLOY_GENERATOR_MARKER_LOG"] = str(generator_marker_log)
        environment["DEPLOY_FORK_IMAGE_LOG"] = str(fork_image_log)
        environment["DEPLOY_RESTORED_FORK_IMAGE_LOG"] = str(restored_fork_image_log)
        environment["DEPLOY_DATA_DIR_LOG"] = str(data_dir_log)
        environment["USERPROFILE"] = str(user_profile)
        environment["HERMES_FORK_IMAGE"] = "ghcr.io/untrusted/not-the-pinned-image"
        environment["DEPLOY_PYTHON"] = sys.executable
        environment["DEPLOY_FAKE_DOCKER"] = str(fake_docker_runner)
        result = subprocess.run(
            [
                _powershell(),
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(ROOT / "docker" / "deploy-noclone.ps1"),
                "-InstallDir",
                str(install),
                "-RepoRawUrl",
                base_url,
                "-EnvTemplateUrl",
                f"{base_url}/docker/hermes-env.example",
                "-SecretsGeneratorUrl",
                f"{base_url}/docker/generate-secrets.ps1",
            ],
            cwd=tmp_path,
            env=environment,
            text=True,
            capture_output=True,
            check=False,
        )
    finally:
        server.shutdown()
        server.server_close()
        server_thread.join(timeout=5)

    assert result.returncode == 0, result.stderr
    assert event_log.read_text(encoding="utf-8").splitlines() == [
        "version",
        "generator",
        "migration",
        "up",
    ]
    assert (
        (install / "docker-compose.windows.yml")
        .read_text(encoding="utf-8")
        .startswith("# downloaded current compose")
    )
    assert (install / "docker" / "hermes-config.yaml").is_file()
    assert (install / "docker" / "hermes-env.example").is_file()
    assert (install / "docker" / "generate-secrets.ps1").is_file()
    assert (install / "docker" / "migrate-deployment-security.py").is_file()
    migration_args = json.loads(migration_log.read_text(encoding="utf-8"))
    assert "--no-deps" in migration_args
    assert "--no-TTY" in migration_args
    assert "gateway" in migration_args
    assert "/opt/migrate-deployment-security.py" in migration_args
    volume_index = migration_args.index("--volume")
    assert migration_args[volume_index + 1].endswith(
        r"\docker\migrate-deployment-security.py:/opt/migrate-deployment-security.py:ro"
    )
    assert generator_marker_log.read_text(encoding="utf-8") == ""
    assert fork_image_log.read_text(encoding="utf-8") == PINNED_IMAGE
    assert restored_fork_image_log.read_text(encoding="utf-8") == (
        "ghcr.io/untrusted/not-the-pinned-image"
    )
    assert (
        Path(data_dir_log.read_text(encoding="utf-8").strip()).resolve()
        == (user_profile / ".hermes").resolve()
    )
    assert (user_profile / ".hermes" / "existing-state").read_text(
        encoding="utf-8"
    ) == "preserved\n"


@pytest.mark.platforms("windows")
@pytest.mark.parametrize(
    ("api_source", "should_succeed"),
    (
        ("a" * 64, True),
        (f'"{"a" * 64}"', False),
    ),
)
def test_powershell_full_deploy_generates_migrates_before_compose_in_child(
    tmp_path: Path,
    api_source: str,
    should_succeed: bool,
) -> None:
    repo = tmp_path / "hermes-agent"
    docker_dir = repo / "docker"
    docker_dir.mkdir(parents=True)
    shutil.copy2(ROOT / "docker" / "deploy.ps1", docker_dir / "deploy.ps1")
    shutil.copy2(
        ROOT / "docker" / "migrate-deployment-security.py",
        docker_dir / "migrate-deployment-security.py",
    )
    (docker_dir / "generate-secrets.ps1").write_text(
        """param([string]$DataDir, [switch]$Rotate)
New-Item -ItemType Directory -Force -Path $DataDir | Out-Null
@(
    'API_SERVER_KEY=__API_SOURCE__'
    'HERMES_DASHBOARD_BASIC_AUTH_USERNAME=hermes-1111111111111111'
    'HERMES_DASHBOARD_BASIC_AUTH_PASSWORD=bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb'
    'HERMES_DASHBOARD_BASIC_AUTH_SECRET=cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc'
    'WEIXIN_ALLOW_ALL_USERS=0'
    'GATEWAY_ALLOW_ALL_USERS=false'
    'WEIXIN_DM_POLICY=disabled'
    'WEIXIN_GROUP_POLICY=disabled'
    'WEIXIN_BASE_URL=https://ilinkai.weixin.qq.com'
) | Set-Content -Encoding ASCII (Join-Path $DataDir '.env')
Add-Content -LiteralPath $env:DEPLOY_EVENT_LOG -Value 'generator'
Set-Content -LiteralPath $env:DEPLOY_DATA_DIR_LOG -Value $DataDir
$env:DEPLOY_GENERATOR_MARKER = 'leaked-from-parent'
""".replace("__API_SOURCE__", api_source),
        encoding="utf-8",
    )
    (repo / "docker-compose.yml").write_text("services: {}\n", encoding="utf-8")

    fake_docker_dir = tmp_path / "fake-bin"
    fake_docker_dir.mkdir()
    fake_docker_runner = fake_docker_dir / "fake_docker.py"
    fake_docker_runner.write_text(
        """import json
import os
import sys
from pathlib import Path

args = sys.argv[1:]
event = None
if args[:2] == ['compose', 'version']:
    event = 'version'
elif args[:1] == ['compose'] and len(args) > 3:
    if args[3] == 'run':
        event = 'migration'
        Path(os.environ['DEPLOY_MIGRATION_ARGS_LOG']).write_text(json.dumps(args), encoding='utf-8')
        Path(os.environ['DEPLOY_GENERATOR_MARKER_LOG']).write_text(
            os.environ.get('DEPLOY_GENERATOR_MARKER', ''), encoding='utf-8')
        Path(os.environ['DEPLOY_FORK_IMAGE_LOG']).write_text(
            os.environ.get('HERMES_FORK_IMAGE', '__unset__'), encoding='utf-8')
    elif args[3] == 'up':
        event = 'up'
        Path(os.environ['DEPLOY_RESTORED_FORK_IMAGE_LOG']).write_text(
            os.environ.get('HERMES_FORK_IMAGE', '__unset__'), encoding='utf-8')
if event:
    with open(os.environ['DEPLOY_EVENT_LOG'], 'a', encoding='utf-8') as stream:
        stream.write(event + '\\n')
""",
        encoding="utf-8",
    )
    (fake_docker_dir / "docker.cmd").write_text(
        '@"%DEPLOY_PYTHON%" "%DEPLOY_FAKE_DOCKER%" %*\r\n',
        encoding="utf-8",
    )

    event_log = tmp_path / "events.log"
    migration_log = tmp_path / "migration-args.json"
    generator_marker_log = tmp_path / "generator-marker.txt"
    fork_image_log = tmp_path / "fork-image.txt"
    restored_fork_image_log = tmp_path / "restored-fork-image.txt"
    data_dir_log = tmp_path / "data-dir.txt"
    user_profile = tmp_path / "user-home"
    windows_data = user_profile / ".hermes"
    windows_data.mkdir(parents=True)
    (windows_data / "existing-state").write_text("preserved\n", encoding="utf-8")
    environment = os.environ.copy()
    environment["PATH"] = f"{fake_docker_dir}{os.pathsep}{environment['PATH']}"
    environment["DEPLOY_EVENT_LOG"] = str(event_log)
    environment["DEPLOY_MIGRATION_ARGS_LOG"] = str(migration_log)
    environment["DEPLOY_GENERATOR_MARKER_LOG"] = str(generator_marker_log)
    environment["DEPLOY_FORK_IMAGE_LOG"] = str(fork_image_log)
    environment["DEPLOY_RESTORED_FORK_IMAGE_LOG"] = str(restored_fork_image_log)
    environment["DEPLOY_DATA_DIR_LOG"] = str(data_dir_log)
    environment["USERPROFILE"] = str(user_profile)
    environment["HERMES_FORK_IMAGE"] = "ghcr.io/untrusted/not-the-pinned-image"
    environment["DEPLOY_PYTHON"] = sys.executable
    environment["DEPLOY_FAKE_DOCKER"] = str(fake_docker_runner)

    result = subprocess.run(
        [
            _powershell(),
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            "docker/deploy.ps1",
        ],
        cwd=repo,
        env=environment,
        text=True,
        capture_output=True,
        check=False,
    )

    if not should_succeed:
        assert result.returncode != 0
        assert "not a canonical generated value" in result.stderr
        assert event_log.read_text(encoding="utf-8").splitlines() == [
            "version",
            "generator",
        ]
        assert not migration_log.exists()
        return

    assert result.returncode == 0, result.stderr
    assert event_log.read_text(encoding="utf-8").splitlines() == [
        "version",
        "generator",
        "migration",
        "up",
    ]
    migration_args = json.loads(migration_log.read_text(encoding="utf-8"))
    assert "--no-deps" in migration_args
    assert "--no-TTY" in migration_args
    assert "gateway" in migration_args
    assert "/opt/migrate-deployment-security.py" in migration_args
    volume_index = migration_args.index("--volume")
    assert migration_args[volume_index + 1].endswith(
        r"\docker\migrate-deployment-security.py:/opt/migrate-deployment-security.py:ro"
    )
    assert generator_marker_log.read_text(encoding="utf-8") == ""
    assert fork_image_log.read_text(encoding="utf-8") == PINNED_IMAGE
    assert restored_fork_image_log.read_text(encoding="utf-8") == (
        "ghcr.io/untrusted/not-the-pinned-image"
    )
    assert (
        Path(data_dir_log.read_text(encoding="utf-8").strip()).resolve()
        == (user_profile / ".hermes").resolve()
    )
    assert (user_profile / ".hermes" / "existing-state").read_text(
        encoding="utf-8"
    ) == "preserved\n"
