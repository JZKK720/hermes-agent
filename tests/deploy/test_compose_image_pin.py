import re
from pathlib import Path

from ruamel.yaml import YAML

ROOT = Path(__file__).resolve().parents[2]
EXPECTED = (
    "ghcr.io/jzkk720/hermes-agent:v1.1.1-198.g27e49c3"
    "@sha256:5b0c60efd8af3a0ed69c2523d49e71abebe5e078220c8c83bb439bfb8f7d3b15"
)
COMPOSE_HERMES_SERVICES = (
    ("docker-compose.yml", ("security-migrate", "hermes-web", "hermes-gateway")),
    ("docker-compose.upstream.yml", ("security-migrate", "hermes-gateway")),
    ("docker-compose.windows.yml", ("security-migrate", "gateway", "dashboard")),
)
COMPOSE_GATEWAY_SERVICES = (
    ("docker-compose.yml", "hermes-gateway"),
    ("docker-compose.upstream.yml", "hermes-gateway"),
    ("docker-compose.windows.yml", "gateway"),
)
# docker-compose.yml still runs a separate dashboard container; the upstream lane
# serves the Webapp from the gateway listener instead (plan 015).
WEB_HEALTHCHECK_COMPOSE_FILES = ("docker-compose.yml",)
WEB_HEALTHCHECK_URL = "http://127.0.0.1:9119/api/health"
#: Lane where the gateway's own listener serves the Webapp, so the dashboard
#: container (and its relayed /api/ws) must not come back.
GATEWAY_WEBAPP_LANE = "docker-compose.upstream.yml"
WEBAPP_PORT_PUBLISH = "127.0.0.1:9119:9119"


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


def test_gateway_webapp_lane_serves_9119_from_the_gateway() -> None:
    """The upstream lane must not reintroduce the separate dashboard container.

    `hermes dashboard` relays /api/ws to the gateway's private loopback listener,
    an OS-assigned port inside the gateway's own network namespace. A bridge
    sibling cannot reach that address, so the browser showed "gateway sidecar
    disconnected — gave up after 5 attempts". Serving the Webapp from the gateway
    listener answers /api/ws in process. See plan 015.
    """
    yaml = YAML(typ="safe")
    compose = yaml.load((ROOT / GATEWAY_WEBAPP_LANE).read_text(encoding="utf-8"))
    services = compose["services"]

    assert "hermes-web" not in services, (
        f"{GATEWAY_WEBAPP_LANE} still declares a hermes-web dashboard container, whose "
        "/api/ws relay cannot reach the gateway across a bridge network"
    )
    assert WEBAPP_PORT_PUBLISH in services["hermes-gateway"]["ports"], (
        f"{GATEWAY_WEBAPP_LANE}: hermes-gateway does not publish {WEBAPP_PORT_PUBLISH}, so the "
        "Webapp it serves on webapp.port is unreachable from the host"
    )
    depends = services["hermes-gateway"].get("depends_on") or {}
    assert "hermes-web" not in depends, (
        f"{GATEWAY_WEBAPP_LANE}: hermes-gateway still depends on the removed hermes-web service"
    )
