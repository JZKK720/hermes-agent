#!/usr/bin/env python3
"""Provision (or strip) ai-memory hooks for a Hermes profile.

Called by the ``ai-memory-hooks-init`` one-shot in
``docker-compose.upstream.yml`` (services ``ai-memory-bin-init`` / ``ai-memory-hooks-init``) before ``hermes-gateway`` starts, or run
manually against a host bind directory.

Idempotent and ownership-safe:
- Only writes files when their parsed content changes (preserves mtimes).
- Atomic temp+replace; restores ``uid:gid`` (default 10000:10000) and mode 0600
  after replacing config.yaml so the non-root gateway never loses read access.
- When ``enabled=False`` (``AI_MEMORY_HOOKS_ENABLED=0``), pre-seeds ``config.yaml``
  from the template with ai-memory hooks stripped so Hermes's ``seed_one()`` does
  not copy hooks into a fresh volume on first boot.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import shutil
import tempfile
from pathlib import Path
from typing import Any

import yaml

EVENT_FLAGS = {
    "pre_tool_call": "pre-tool-use",
    "post_tool_call": "post-tool-use",
    "on_session_start": "session-start",
    "pre_llm_call": "user-prompt-submit",
    "on_session_end": "stop",
    "on_session_finalize": "session-end",
}

DEFAULT_HOOKS_URL = "http://host.docker.internal:49374"


def _normalize_urls(hooks_url: str) -> tuple[str, str]:
    base = hooks_url.rstrip("/")
    if base.endswith("/mcp"):
        return base[: -len("/mcp")], base
    return base, f"{base}/mcp"


def load_hook_definitions(
    hooks_url: str = DEFAULT_HOOKS_URL,
) -> tuple[dict[str, Any], dict[str, list[dict[str, Any]]]]:
    """Canonical MCP entry and 6 Hermes hook entries for ai-memory.

    Hermes fires ``hooks:`` keys (snake_case) and passes them to ``ai-memory hook
    --event`` which expects CLI event names (e.g. ``on_session_end`` maps to
    ``stop``). Keeping this table in one place prevents event-name drift.
    """
    base, mcp_url = _normalize_urls(hooks_url)
    mcp_entry = {"url": mcp_url, "enabled": True, "timeout": 60}
    hooks_out: dict[str, list[dict[str, Any]]] = {}
    for hermes_event, cli_event in EVENT_FLAGS.items():
        hooks_out[hermes_event] = [
            {
                "command": (
                    f"/opt/data/bin/ai-memory --data-dir /opt/data/ai-memory hook "
                    f"--event {cli_event} --agent hermes --server-url {base}"
                ),
                "timeout": 10,
            }
        ]
    return mcp_entry, hooks_out


def _strip_ai_hooks(hooks: Any) -> tuple[dict[str, Any], bool]:
    out: dict[str, Any] = {}
    changed = False
    for ev, entries in (hooks or {}).items():
        if not isinstance(entries, list):
            out[ev] = entries
            continue
        keep = [
            e
            for e in entries
            if not (isinstance(e, dict) and "ai-memory" in str(e.get("command", "")))
        ]
        if keep != entries:
            changed = True
        if keep:
            out[ev] = keep
        elif entries:
            changed = True
    return out, changed


def map_container_path(path: str, cwd_map: list[tuple[str, str]]) -> Path:
    norm = path.replace("\\", "/")
    best: tuple[str, str] | None = None
    for src, dst in cwd_map:
        clean = src.replace("\\", "/").rstrip("/") or "/"
        if norm == clean or (clean != "/" and norm.startswith(clean + "/")):
            if best is None or len(clean) > len(best[0].replace("\\", "/").rstrip("/")):
                best = (src, dst)
    if best is None:
        return Path(path)
    src_clean = best[0].replace("\\", "/").rstrip("/") or "/"
    suffix = norm[len(src_clean) :].lstrip("/")
    return Path(best[1]) / suffix if suffix else Path(best[1])


def _apply_ownership(path: Path, mode: int, uid: int, gid: int) -> None:
    with contextlib.suppress(OSError):
        os.chmod(path, mode)
    if (
        os.name == "posix"
        and hasattr(os, "geteuid")
        and os.geteuid() == 0
        and hasattr(os, "chown")
    ):
        with contextlib.suppress(OSError):
            os.chown(path, uid, gid)


def _put(path: Path, content: str, mode: int, uid: int, gid: int) -> None:
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
        os.replace(tmp, path)
        _apply_ownership(path, mode, uid, gid)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def provision(
    data_dir: Path | str,
    hooks_url: str,
    workspace: str,
    project: str,
    enabled: bool,
    uid: int = 10000,
    gid: int = 10000,
    cwd_map: list[tuple[str, str]] | None = None,
) -> bool:
    """Provision (or strip) ai-memory config in ``data_dir``. Returns True if changed.

    ``hermes-config.yaml`` intentionally carries no ai-memory hooks, so a fresh
    Hermes volume seeded by Hermes itself never gets hooks unless this runs.
    """
    data_dir = Path(data_dir)
    cfg_path = data_dir / "config.yaml"
    changed = False
    cfg = (
        yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
        if cfg_path.is_file()
        else {}
    )
    if not isinstance(cfg, dict):
        raise ValueError(f"{cfg_path} is not a YAML mapping")

    mcp_entry, desired_hooks = load_hook_definitions(hooks_url)

    if enabled:
        new_cfg = dict(cfg)
        mcp_servers = dict(cfg.get("mcp_servers") or {})
        mcp_servers["ai-memory"] = mcp_entry
        new_cfg["mcp_servers"] = mcp_servers

        hooks = dict(cfg.get("hooks") or {})
        for ev, entries in desired_hooks.items():
            current = hooks.get(ev) if isinstance(hooks.get(ev), list) else []
            keep = [
                e
                for e in current
                if not (
                    isinstance(e, dict) and "ai-memory" in str(e.get("command", ""))
                )
            ]
            hooks[ev] = keep + entries
        new_cfg["hooks"] = hooks

        if new_cfg != cfg or not cfg_path.is_file():
            _put(
                cfg_path,
                yaml.safe_dump(new_cfg, sort_keys=False, allow_unicode=True),
                0o600,
                uid,
                gid,
            )
            changed = True
        else:
            _apply_ownership(cfg_path, 0o600, uid, gid)

        allow_path = data_dir / "shell-hooks-allowlist.json"
        old_allow: dict[str, Any] = {}
        if allow_path.is_file():
            with contextlib.suppress(json.JSONDecodeError, OSError, UnicodeDecodeError):
                loaded = json.loads(allow_path.read_text(encoding="utf-8-sig"))
                if isinstance(loaded, dict):
                    old_allow = loaded
        pairs: set[tuple[str, str]] = set()
        for a in old_allow.get("approvals") or []:
            if (
                isinstance(a, dict)
                and isinstance(a.get("event"), str)
                and isinstance(a.get("command"), str)
            ):
                pairs.add((a["event"], a["command"]))
        for ev, entries in desired_hooks.items():
            for e in entries:
                pairs.add((ev, e["command"]))
        new_allow = {
            "approvals": [{"event": ev, "command": cmd} for ev, cmd in sorted(pairs)]
        }
        if new_allow != old_allow or not allow_path.is_file():
            _put(
                allow_path,
                json.dumps(new_allow, indent=2, sort_keys=True) + "\n",
                0o600,
                uid,
                gid,
            )
            changed = True
        else:
            _apply_ownership(allow_path, 0o600, uid, gid)

        marker_text = (
            f"workspace = {json.dumps(workspace)}\nproject = {json.dumps(project)}\n"
        )
        tcwd = str(((new_cfg.get("terminal") or {}).get("cwd")) or "/workspace")
        candidates = [
            tcwd,
            str(data_dir / "workspace"),
            "/opt/data/workspace",
            "/workspace",
        ]
        seen: set[Path] = set()
        for cand in candidates:
            resolved = (
                map_container_path(cand, cwd_map or [])
                if cand.startswith(("/", "\\"))
                else Path(cand)
            )
            norm = cand.replace("\\", "/")
            if norm.startswith("/opt/data/"):
                mapped = data_dir / norm[len("/opt/data/") :]
                if mapped.is_dir():
                    resolved = mapped
            if not resolved.is_dir() or resolved in seen:
                continue
            seen.add(resolved)
            marker = resolved / ".ai-memory.toml"
            current = (
                marker.read_text(encoding="utf-8-sig") if marker.is_file() else None
            )
            if current != marker_text:
                _put(marker, marker_text, 0o644, uid, gid)
                changed = True

        bin_path = data_dir / "bin" / "ai-memory"
        if bin_path.is_file():
            _apply_ownership(bin_path, 0o755, uid, gid)
    elif cfg_path.is_file() and "hooks" in cfg:
        hooks, stripped = _strip_ai_hooks(cfg.get("hooks"))
        if stripped:
            cfg["hooks"] = hooks
            _put(
                cfg_path,
                yaml.safe_dump(cfg, sort_keys=False, allow_unicode=True),
                0o600,
                uid,
                gid,
            )
            changed = True
        else:
            _apply_ownership(cfg_path, 0o600, uid, gid)

    return changed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Configure ai-memory hooks for Hermes."
    )
    parser.add_argument("--data-dir", default="/opt/data")
    parser.add_argument(
        "--seed", default=str(Path(__file__).resolve().parent / "hermes-config.yaml")
    )
    parser.add_argument("--hooks-url", default=DEFAULT_HOOKS_URL)
    parser.add_argument("--workspace", default="default")
    parser.add_argument("--project", default="cubecloud-agent")
    parser.add_argument(
        "--enabled",
        default="1",
        help="1/true/yes enables; 0/false/no strips ai-memory hooks",
    )
    parser.add_argument("--uid", type=int, default=10000)
    parser.add_argument("--gid", type=int, default=10000)
    parser.add_argument(
        "--cwd-map", action="append", default=[], metavar="CONTAINER=HOST"
    )
    args = parser.parse_args(argv)

    cwd_map: list[tuple[str, str]] = []
    for item in args.cwd_map:
        if "=" not in item:
            raise SystemExit(f"--cwd-map expects CONTAINER=HOST, got {item!r}")
        src, dst = item.split("=", 1)
        cwd_map.append((src, dst))

    enabled = str(args.enabled).strip().lower() in ("1", "true", "yes")
    data_dir = Path(args.data_dir)
    if not data_dir.is_dir():
        print(f"data-dir {data_dir} does not exist; nothing to do")
        return 0

    changed = provision(
        data_dir,
        args.hooks_url,
        args.workspace,
        args.project,
        enabled,
        args.uid,
        args.gid,
        cwd_map,
    )
    state = "enabled" if enabled else "disabled"
    print(
        f"ai-memory hooks {state} ({'updated' if changed else 'unchanged'}) in {data_dir}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
