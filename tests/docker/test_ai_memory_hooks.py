"""Tests for the Hermes ai-memory hook bootstrap script and compose overlay."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest
import yaml

_REPO = Path(__file__).resolve().parents[2]
_SCRIPT = _REPO / "docker" / "ai-memory-hooks.py"
_OVERLAY = _REPO / "docker-compose.upstream.yml"


def _load_module():
    spec = importlib.util.spec_from_file_location("ai_memory_hooks", _SCRIPT)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def mod():
    return _load_module()


def test_canonical_hook_definitions_use_valid_cli_event_names(mod) -> None:
    mcp, hooks = mod.load_hook_definitions("http://host.docker.internal:49374")
    assert mcp["url"] == "http://host.docker.internal:49374/mcp"
    expected_events = {
        "pre_tool_call": "pre-tool-use",
        "post_tool_call": "post-tool-use",
        "on_session_start": "session-start",
        "pre_llm_call": "user-prompt-submit",
        "on_session_end": "stop",
        "on_session_finalize": "session-end",
    }
    assert set(hooks) == set(expected_events)
    for hermes_event, cli_event in expected_events.items():
        cmd = hooks[hermes_event][0]["command"]
        assert f"--event {cli_event} " in cmd
        assert "--server-url http://host.docker.internal:49374" in cmd

    mcp2, hooks2 = mod.load_hook_definitions("http://host.docker.internal:49374/mcp")
    assert mcp2 == mcp and hooks2 == hooks


def test_enabled_merge_is_idempotent_and_consented(mod, tmp_path: Path) -> None:
    data = tmp_path / "data"
    (data / "workspace").mkdir(parents=True)
    (data / "config.yaml").write_text(
        yaml.safe_dump(
            {
                "terminal": {"backend": "local", "cwd": "/workspace"},
                "model": {"default": "keep-me"},
                "hooks": {"pre_tool_call": [{"command": "/my/custom-hook"}]},
            }
        ),
        encoding="utf-8",
    )

    changed = mod.provision(
        data, "http://host.docker.internal:49374", "default", "cubecloud-agent", True
    )
    assert changed

    cfg = yaml.safe_load((data / "config.yaml").read_text(encoding="utf-8"))
    assert cfg["model"]["default"] == "keep-me"
    assert (
        cfg["mcp_servers"]["ai-memory"]["url"]
        == "http://host.docker.internal:49374/mcp"
    )
    assert (
        next(e["command"] for e in cfg["hooks"]["pre_tool_call"]) == "/my/custom-hook"
    )
    assert len(cfg["hooks"]["pre_tool_call"]) == 2

    allow = json.loads(
        (data / "shell-hooks-allowlist.json").read_text(encoding="utf-8")
    )
    pairs = {(a["event"], a["command"]) for a in allow["approvals"]}
    ai_pairs = set()
    for ev, entries in cfg["hooks"].items():
        for e in entries:
            if "ai-memory" in e["command"]:
                assert (ev, e["command"]) in pairs
                ai_pairs.add((ev, e["command"]))
    assert len(ai_pairs) == 6

    marker = data / "workspace" / ".ai-memory.toml"
    assert 'project = "cubecloud-agent"' in marker.read_text(encoding="utf-8")

    mtime = (data / "config.yaml").stat().st_mtime_ns
    changed2 = mod.provision(
        data, "http://host.docker.internal:49374", "default", "cubecloud-agent", True
    )
    assert not changed2
    assert (data / "config.yaml").stat().st_mtime_ns == mtime


def test_disabled_strips_hooks_without_touching_existing_config(
    mod, tmp_path: Path
) -> None:
    data = tmp_path / "data"
    data.mkdir()
    cfg_path = data / "config.yaml"
    cfg_path.write_text(
        yaml.safe_dump(
            {
                "model": {"default": "keep-model"},
                "hooks": {
                    "pre_tool_call": [
                        {
                            "command": "/opt/data/bin/ai-memory --data-dir /opt/data/ai-memory hook --event pre-tool-use"
                        },
                        {"command": "/keep/my-hook"},
                    ]
                },
            }
        ),
        encoding="utf-8",
    )
    changed = mod.provision(
        data, "http://host.docker.internal:49374", "default", "cubecloud-agent", False
    )
    assert changed
    cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    assert cfg["model"]["default"] == "keep-model"
    assert cfg["hooks"]["pre_tool_call"] == [{"command": "/keep/my-hook"}]

    fresh = tmp_path / "fresh"
    fresh.mkdir()
    mod.provision(
        fresh, "http://host.docker.internal:49374", "default", "cubecloud-agent", False
    )
    assert not (fresh / "config.yaml").exists()


def test_cwd_map_writes_marker_to_mapped_host_workspace(mod, tmp_path: Path) -> None:
    data = tmp_path / "data"
    data.mkdir()
    host_ws = tmp_path / "host-ws"
    host_ws.mkdir()

    mod.provision(
        data,
        "http://host.docker.internal:49374",
        "default",
        "cubecloud-agent",
        True,
        cwd_map=[("/workspace", str(host_ws))],
    )
    assert 'project = "cubecloud-agent"' in (host_ws / ".ai-memory.toml").read_text(
        encoding="utf-8"
    )


def test_main_cli_round_trip(mod, tmp_path: Path) -> None:
    data = tmp_path / "data"
    data.mkdir()
    assert (
        mod.main(
            [
                "--data-dir",
                str(data),
                "--enabled",
                "1",
                "--project",
                "cubecloud-agent",
            ]
        )
        == 0
    )
    cfg = yaml.safe_load((data / "config.yaml").read_text(encoding="utf-8"))
    assert len(cfg["hooks"]) == 6

    assert mod.main(["--data-dir", str(data), "--enabled", "0"]) == 0
    cfg2 = yaml.safe_load((data / "config.yaml").read_text(encoding="utf-8"))
    ai_left = sum(
        1
        for v in (cfg2.get("hooks") or {}).values()
        for e in v
        if "ai-memory" in str(e.get("command", ""))
    )
    assert ai_left == 0


def test_overlay_structure() -> None:
    doc = yaml.safe_load(_OVERLAY.read_text(encoding="utf-8"))
    services = doc["services"]

    hook_init = services["ai-memory-hooks-init"]
    assert hook_init["user"] == "0:0"
    assert hook_init["restart"] == "no"
    assert any("ai-memory-hooks.py" in str(v) for v in hook_init["volumes"])
    assert any("./data:/opt/data" in str(v) for v in hook_init["volumes"])
    assert not any("hermes-config.yaml" in str(v) for v in hook_init["volumes"])

    dep = services["hermes-gateway"]["depends_on"]["ai-memory-hooks-init"]
    assert dep["condition"] == "service_completed_successfully"
    assert "AI_MEMORY_HOOKS_ENABLED:-0}" in yaml.safe_dump(doc)
