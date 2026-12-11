import re
from pathlib import Path

from ruamel.yaml import YAML

ROOT = Path(__file__).resolve().parents[2]
EXPECTED = (
    "ghcr.io/jzkk720/hermes-agent:sha-251d267"
    "@sha256:a7bc6e57af887845da86f1fcc1564ecce6eb51f3d01d4b3b88bb74a7b21f204a"
)
COMPOSE_HERMES_SERVICES = (
    ("docker-compose.yml", ("hermes-web", "hermes-gateway")),
    ("docker-compose.upstream.yml", ("hermes-web", "hermes-gateway")),
    ("docker-compose.windows.yml", ("gateway", "dashboard")),
)
WEB_HEALTHCHECK_COMPOSE_FILES = (
    "docker-compose.yml",
    "docker-compose.upstream.yml",
)
WEB_HEALTHCHECK_URL = "http://127.0.0.1:9119/api/health"


def test_all_compose_lanes_pin_same_hermes_digest() -> None:
    yaml = YAML(typ="safe")

    for name, hermes_services in COMPOSE_HERMES_SERVICES:
        compose = yaml.load((ROOT / name).read_text(encoding="utf-8"))
        services = compose["services"]

        for service_name in hermes_services:
            assert service_name in services, f"{name} is missing {service_name}"
            image = services[service_name].get("image")
            assert isinstance(image, str), f"{name}:{service_name} has no image"
            default = re.fullmatch(r"\$\{HERMES_FORK_IMAGE:-([^}]+)\}", image)
            resolved = default.group(1) if default else image
            assert resolved == EXPECTED, (
                f"{name}:{service_name} resolves to {resolved!r}, expected {EXPECTED!r}"
            )


def test_web_healthcheck_probes_local_health_endpoint() -> None:
    yaml = YAML(typ="safe")

    for name in WEB_HEALTHCHECK_COMPOSE_FILES:
        compose = yaml.load((ROOT / name).read_text(encoding="utf-8"))
        healthcheck = compose["services"]["hermes-web"]["healthcheck"]
        command = healthcheck["test"]
        rendered = " ".join(command)

        assert WEB_HEALTHCHECK_URL in rendered, (
            f"{name}: hermes-web healthcheck does not use {WEB_HEALTHCHECK_URL}"
        )
        assert "/api/status" not in rendered, (
            f"{name}: hermes-web healthcheck must not probe /api/status"
        )
