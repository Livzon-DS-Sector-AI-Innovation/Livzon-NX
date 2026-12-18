import pytest

from app.shared.feishu_sync_status import sync_issue


@pytest.mark.parametrize(
    ("reason", "hint"),
    [
        ("WrongTableId", "数据表"),
        ("表头", "模板"),
        ("Forbidden", "权限"),
        ("Timeout", "超时"),
        ("other", "业务页"),
    ],
)
def test_provider_message_never_echoed(reason, hint):
    message = sync_issue(reason + " sensitive details")
    assert hint in message and "sensitive" not in message
