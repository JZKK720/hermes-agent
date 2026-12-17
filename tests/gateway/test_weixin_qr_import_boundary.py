"""Behavioral tests for the fork's dashboard-owned Weixin QR protocol bridge."""

from __future__ import annotations

import json
import os

import pytest

from gateway.platforms.weixin_qr_session import (
    _normalise_ilink_base_url,
    save_weixin_account,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("https://ilinkai.weixin.qq.com", "https://ilinkai.weixin.qq.com"),
        ("https://ilinkai.wechat.com", "https://ilinkai.weixin.qq.com"),
        ("http://ilinkai.weixin.qq.com", "https://ilinkai.weixin.qq.com"),
        ("https://ilinkai.weixin.qq.com.evil.com", "https://ilinkai.weixin.qq.com"),
        ("", "https://ilinkai.weixin.qq.com"),
    ],
)
def test_normalisation_is_exact_host_and_falls_back_to_canonical(raw: str, expected: str) -> None:
    assert _normalise_ilink_base_url(raw) == expected


def test_save_weixin_account_writes_private_plugin_compatible_state(tmp_path) -> None:
    save_weixin_account(
        str(tmp_path),
        account_id="acc-1",
        token="secret-token",
        base_url="https://ilinkai.weixin.qq.com",
        user_id="user-1",
    )

    account = tmp_path / "weixin" / "accounts" / "acc-1.json"
    payload = json.loads(account.read_text(encoding="utf-8"))

    assert payload["token"] == "secret-token"
    assert payload["base_url"] == "https://ilinkai.weixin.qq.com"
    assert payload["user_id"] == "user-1"
    assert payload["saved_at"].endswith("Z")
    if os.name != "nt":
        assert account.stat().st_mode & 0o777 == 0o600
