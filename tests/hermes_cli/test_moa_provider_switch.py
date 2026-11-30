"""Switching AWAY from the virtual ``moa`` provider must not lose the custom endpoint.

Picking MoA in the model picker writes the virtual route shape::

    model:
      provider: moa
      default: default
      base_url: moa://local
      api_mode: chat_completions

``moa://local`` is a purely fictional sentinel: the MoA runtime never reads
``model.base_url`` (``runtime_provider._resolve_requested_shortcuts`` returns the
sentinel from the requested name alone, and ``hermes_cli/providers.py`` declares
it as the overlay's ``base_url_override``). Persisting it therefore overwrites
the user's REAL endpoint — the Ollama/OpenAI-compatible URL the MoA presets
themselves point at.

The next pick back to Custom has no endpoint left to fall back on. The bare-custom
completion in ``_bare_custom_provider_def`` gets an empty string and the pick dies
with::

    Unknown provider 'custom'. Check 'hermes model' for available providers,
    or define it in config.yaml under 'providers:'

``_config_base_url_trustworthy_for_bare_custom`` cannot rescue it either: the rule
keys off ``model.provider``, and ``moa`` resolves to neither ``custom`` nor a
local-server alias, so even the preserved URL would be rejected.

The fix keeps the last real endpoint on the ``moa`` assignment (the runtime
ignores it) so the way back resolves. See docs/plans/010-moa-provider-switch.md.
"""

import importlib
import sys

import pytest


@pytest.fixture()
def isolated_home(tmp_path, monkeypatch):
    home = tmp_path / ".hermes"
    home.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(home))
    import hermes_cli.config as config_mod

    importlib.reload(config_mod)
    yield home
    importlib.reload(config_mod)


def _write_custom_config(home):
    (home / "config.yaml").write_text(
        "model:\n"
        "  default: deepseek-v4.1-flash:1017-cloud\n"
        "  provider: custom\n"
        "  base_url: http://host.docker.internal:11434/v1\n"
        "  api_mode: chat_completions\n",
        encoding="utf-8",
    )


def _model_cfg(home):
    import hermes_yaml as yaml

    return (yaml.safe_load((home / "config.yaml").read_text(encoding="utf-8")) or {}).get("model", {})


def test_switching_to_moa_keeps_the_real_custom_endpoint(isolated_home):
    """Selecting MoA must not overwrite the endpoint the user configured."""
    from hermes_cli.web_server_config import _apply_model_assignment_sync

    _write_custom_config(isolated_home)
    _apply_model_assignment_sync("main", "moa", "default", "", "", "")

    model = _model_cfg(isolated_home)
    assert model.get("provider") == "moa"
    # The virtual sentinel must not be the only thing left on disk.
    assert model.get("base_url") != "moa://local"
    assert model.get("base_url") == "http://host.docker.internal:11434/v1"


def test_switching_back_from_moa_to_custom_resolves(isolated_home):
    """The round trip the user actually performs: Custom -> MoA -> Custom."""
    from hermes_cli.web_server_config import _apply_model_assignment_sync

    _write_custom_config(isolated_home)
    _apply_model_assignment_sync("main", "moa", "default", "", "", "")
    # A model-picker pick POSTs provider+model only — no base_url in the body.
    _apply_model_assignment_sync("main", "custom", "deepseek-v4.1-flash:1017-cloud", "", "", "")

    model = _model_cfg(isolated_home)
    assert model.get("provider") == "custom"
    assert model.get("default") == "deepseek-v4.1-flash:1017-cloud"
    assert model.get("base_url") == "http://host.docker.internal:11434/v1"


def test_moa_pick_is_still_a_virtual_route(isolated_home):
    """Guard the intent: the runtime must still see MoA, not a custom endpoint."""
    from hermes_cli.web_server_config import _apply_model_assignment_sync

    _write_custom_config(isolated_home)
    _apply_model_assignment_sync("main", "moa", "default", "", "", "")

    model = _model_cfg(isolated_home)
    assert model.get("provider") == "moa"
    assert model.get("default") == "default"
