from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
REQUIRED_CREDENTIALS = (
    "API_SERVER_KEY",
    "HERMES_DASHBOARD_BASIC_AUTH_USERNAME",
    "HERMES_DASHBOARD_BASIC_AUTH_PASSWORD",
    "HERMES_DASHBOARD_BASIC_AUTH_SECRET",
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
    shutil.copy2(ROOT / "docker" / "generate-secrets.sh", docker_dir / "generate-secrets.sh")
    shutil.copy2(ROOT / "docker" / "hermes-env.example", docker_dir / "hermes-env.example")
    return repo


def _write_credential_env(path: Path) -> None:
    path.write_text(
        "\n".join(
            [
                "# retained comment",
                "WEIXIN_ALLOW_ALL_USERS=1",
                "UNRELATED_SETTING=keep-exactly",
                *(
                    f"{key}=existing-{index}"
                    for index, key in enumerate(REQUIRED_CREDENTIALS)
                ),
                "GATEWAY_ALLOW_ALL_USERS=true",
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
    assert values["WEIXIN_ALLOW_ALL_USERS"] == "0"
    assert values["GATEWAY_ALLOW_ALL_USERS"] == "false"
    assert all(values[key] == before_credentials[key] for key in REQUIRED_CREDENTIALS)
    assert [
        line
        for line in env_file.read_text(encoding="utf-8").splitlines()
        if not line.startswith(("WEIXIN_ALLOW_ALL_USERS=", "GATEWAY_ALLOW_ALL_USERS="))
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
    assert values["WEIXIN_ALLOW_ALL_USERS"] == "0"
    assert values["GATEWAY_ALLOW_ALL_USERS"] == "false"
    assert all(values[key] and values[key] != old_values[key] for key in REQUIRED_CREDENTIALS)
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
    shutil.copy2(ROOT / "docker" / "hermes-env.example", docker_dir / "hermes-env.example")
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
    assert migrated_values["WEIXIN_ALLOW_ALL_USERS"] == "0"
    assert migrated_values["GATEWAY_ALLOW_ALL_USERS"] == "false"
    assert env_file.read_text(encoding="utf-8").count("UNRELATED_SETTING=keep-exactly") == 1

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
    assert rotated_values["WEIXIN_ALLOW_ALL_USERS"] == "0"
    assert rotated_values["GATEWAY_ALLOW_ALL_USERS"] == "false"
    assert all(
        rotated_values[key] != migrated_values[key] for key in REQUIRED_CREDENTIALS
    )
    output = first.stdout + first.stderr + second.stdout + second.stderr + rotated.stdout + rotated.stderr
    assert not any(rotated_values[key] in output for key in REQUIRED_CREDENTIALS)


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
        *" run "*) printf 'migration\\n' >> "$DEPLOY_EVENT_LOG" ;;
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
    return environment


def test_shell_deploy_migrates_persisted_config_before_compose(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "hermes-agent"
    docker_dir = repo / "docker"
    docker_dir.mkdir(parents=True)
    shutil.copy2(ROOT / "docker" / "deploy.sh", docker_dir / "deploy.sh")
    (docker_dir / "generate-secrets.sh").write_text(
        """#!/usr/bin/env bash
mkdir -p data
cat > data/.env <<'EOF'
API_SERVER_KEY=api
HERMES_DASHBOARD_BASIC_AUTH_USERNAME=user
HERMES_DASHBOARD_BASIC_AUTH_PASSWORD=password
HERMES_DASHBOARD_BASIC_AUTH_SECRET=secret
EOF
""",
        encoding="utf-8",
    )
    (repo / "docker-compose.yml").write_text("services: {}\n", encoding="utf-8")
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
        "migration",
        "up",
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
    (site / "docker-compose.upstream.yml").write_text(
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
    (site_docker / "generate-secrets.ps1").write_text(
        """param([switch]$Rotate)
$repo = Split-Path -Parent $PSScriptRoot
New-Item -ItemType Directory -Force -Path (Join-Path $repo 'data') | Out-Null
@(
    'API_SERVER_KEY=api'
    'HERMES_DASHBOARD_BASIC_AUTH_USERNAME=user'
    'HERMES_DASHBOARD_BASIC_AUTH_PASSWORD=password'
    'HERMES_DASHBOARD_BASIC_AUTH_SECRET=secret'
    'WEIXIN_ALLOW_ALL_USERS=0'
    'GATEWAY_ALLOW_ALL_USERS=false'
) | Set-Content -Encoding ASCII (Join-Path $repo 'data/.env')
Add-Content -LiteralPath $env:DEPLOY_EVENT_LOG -Value 'generator'
""",
        encoding="utf-8",
    )

    install = tmp_path / "install"
    (install / "docker").mkdir(parents=True)
    (install / "data").mkdir()
    (install / "docker-compose.upstream.yml").write_text(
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
        """import base64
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
        code = args[args.index('-c') + 1]
        marker = "base64.b64decode('"
        if marker in code:
            encoded = code.split(marker, 1)[1].split("')", 1)[0]
            code = base64.b64decode(encoded).decode('utf-8')
        Path(os.environ['DEPLOY_MIGRATION_CODE_LOG']).write_text(code, encoding='utf-8')
    elif args[3] == 'up':
        event = 'up'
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
        migration_log = tmp_path / "migration-code.txt"
        environment = os.environ.copy()
        environment["PATH"] = f"{fake_docker_dir}{os.pathsep}{environment['PATH']}"
        environment["DEPLOY_EVENT_LOG"] = str(event_log)
        environment["DEPLOY_MIGRATION_CODE_LOG"] = str(migration_log)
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
                "install",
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
    assert (install / "docker-compose.upstream.yml").read_text(
        encoding="utf-8"
    ).startswith("# downloaded current compose")
    assert (install / "docker" / "hermes-config.yaml").is_file()
    assert (install / "docker" / "hermes-env.example").is_file()
    assert (install / "docker" / "generate-secrets.ps1").is_file()
    migration_code = migration_log.read_text(encoding="utf-8")
    for key in (
        "dm_policy",
        "group_policy",
        "username",
        "password",
        "password_hash",
        "secret",
        "https://ilinkai.weixin.qq.com",
    ):
        assert key in migration_code
