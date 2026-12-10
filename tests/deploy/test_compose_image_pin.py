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
