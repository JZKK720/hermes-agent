import re
from pathlib import Path

from ruamel.yaml import YAML

ROOT = Path(__file__).resolve().parents[2]
EXPECTED = (
    "ghcr.io/jzkk720/hermes-agent:v1.0.6-129.gb4eb67b"
    "@sha256:2fcb52b2f074d17ef530fa2133a92a811e43247c2beac3e15b820163266742b2"
)
COMPOSE_HERMES_SERVICES = (
    ("docker-compose.yml", ("security-migrate", "hermes-web", "hermes-gateway")),
    ("docker-compose.upstream.yml", ("security-migrate", "hermes-web", "hermes-gateway")),
    ("docker-compose.windows.yml", ("security-migrate", "gateway", "dashboard")),
)
COMPOSE_GATEWAY_SERVICES = (
    ("docker-compose.yml", "hermes-gateway"),
    ("docker-compose.upstream.yml", "hermes-gateway"),
    ("docker-compose.windows.yml", "gateway"),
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


def test_all_hermes_services_honor_the_same_image_override() -> None:
    yaml = YAML(typ="safe")

    for name, hermes_services in COMPOSE_HERMES_SERVICES:
        services = yaml.load((ROOT / name).read_text(encoding="utf-8"))["services"]

        for service_name in hermes_services:
            image = services[service_name].get("image")
            assert image == "${HERMES_FORK_IMAGE:-" + EXPECTED + "}", (
                f"{name}:{service_name} does not resolve HERMES_FORK_IMAGE consistently"
            )


def test_all_gateway_lanes_enable_the_v1_api_server() -> None:
    yaml = YAML(typ="safe")

    for name, service_name in COMPOSE_GATEWAY_SERVICES:
        services = yaml.load((ROOT / name).read_text(encoding="utf-8"))["services"]
        environment = services[service_name].get("environment", [])

        assert "API_SERVER_ENABLED=true" in environment, (
            f"{name}:{service_name} does not explicitly enable the v1 API server"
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
