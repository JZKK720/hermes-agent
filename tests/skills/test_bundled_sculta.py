from pathlib import Path


REPO = Path(__file__).resolve().parents[2]
SCULTA = REPO / "skills" / "creative" / "sculta"


def test_sculta_is_bundled_with_its_license() -> None:
    skill = SCULTA / "SKILL.md"
    license_file = SCULTA / "LICENSE.txt"

    assert skill.is_file()
    assert "name: sculta" in skill.read_text(encoding="utf-8")
    assert license_file.is_file()
    assert "MIT License" in license_file.read_text(encoding="utf-8")


def test_sculta_skill_pins_its_npm_fallback() -> None:
    skill = (SCULTA / "SKILL.md").read_text(encoding="utf-8")

    assert "npx -y -p sculta-3d@0.6.0 sculta-mcp" in skill
    assert "npx -y -p sculta-3d " not in skill
