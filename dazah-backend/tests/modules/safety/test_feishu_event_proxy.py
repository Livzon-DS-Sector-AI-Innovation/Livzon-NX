from app.modules.safety.feishu import event_client


def test_safety_feishu_websocket_uses_configured_proxy(
    monkeypatch,
) -> None:
    monkeypatch.setenv("FEISHU_HTTPS_PROXY", "http://proxy.example:17890")
    assert event_client._feishu_proxy() == "http://proxy.example:17890"
    monkeypatch.setenv("FEISHU_HTTPS_PROXY", "  ")
    assert event_client._feishu_proxy() is None
