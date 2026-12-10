from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EXPECTED = (
    "ghcr.io/jzkk720/hermes-agent:sha-251d267"
    "@sha256:a7bc6e57af887845da86f1fcc1564ecce6eb51f3d01d4b3b88bb74a7b21f204a"
)


def test_all_compose_lanes_pin_same_hermes_digest() -> None:
    for name in (
        "docker-compose.yml",
        "docker-compose.upstream.yml",
        "docker-compose.windows.yml",
    ):
        text = (ROOT / name).read_text(encoding="utf-8")
        assert EXPECTED in text, f"{name} does not contain the current Hermes pin"
        assert "ghcr.io/jzkk720/hermes-agent:latest" not in text