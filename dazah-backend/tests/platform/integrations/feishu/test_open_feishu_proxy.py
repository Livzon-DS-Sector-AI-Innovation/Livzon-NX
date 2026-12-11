from __future__ import annotations

from app.platform.integrations.feishu.auth import open_feishu_client


def test_feishu_client_uses_the_proxy_only_when_configured(monkeypatch) -> None:
    captured: list[dict[str, object]] = []

    class _Client:
        def __init__(self, **kwargs: object) -> None:
            captured.append(kwargs)

    monkeypatch.setattr(
        "app.platform.integrations.feishu.auth.httpx.AsyncClient", _Client
    )
    monkeypatch.delenv("FEISHU_HTTPS_PROXY", raising=False)
    open_feishu_client(timeout=5)
    assert captured[-1] == {"timeout": 5}

    monkeypatch.setenv("FEISHU_HTTPS_PROXY", "http://proxy.example:17890")
    open_feishu_client(timeout=5)
    assert captured[-1]["proxy"] == "http://proxy.example:17890"
    assert captured[-1]["timeout"] == 5
