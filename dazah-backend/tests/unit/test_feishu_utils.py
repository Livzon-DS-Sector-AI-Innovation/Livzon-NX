import re
from unittest.mock import AsyncMock

import httpx
import pytest

from app.core.exceptions import AppException
from app.platform.integrations.feishu import utils as feishu_utils
from app.platform.integrations.feishu.utils import (
    extract_wiki_node_token,
    normalize_app_token,
    normalize_table_id,
    parse_bitable_url,
    parse_feishu_root_token,
    resolve_wiki_bitable_app_token,
)


@pytest.mark.parametrize(
    "suffix", ["?next=/wiki/Other", "#/wiki/Other", "?next=/base/Other", "#/base/Other"]
)
def test_reference_paths_do_not_come_from_query_or_fragment(suffix: str) -> None:
    url = "https://example.feishu.cn/sheets/doc" + suffix
    assert extract_wiki_node_token(url) is None
    assert parse_bitable_url(url).app_token is None
    assert normalize_app_token(url) is None
    for kind in ("wiki", "bitable"):
        with pytest.raises(ValueError):
            parse_feishu_root_token(url, kind)


def test_copied_link_uses_only_the_actual_node_path() -> None:
    link = "https://tenantlongname.feishu.cn/wiki/Node_3-Z?table=tbl1&next=/base/Other"
    assert normalize_app_token("链接：" + link) is None
    assert (
        normalize_app_token("链接：https://tenantlongname.feishu.cn/sheets/doc") is None
    )
    assert parse_bitable_url(link).table_id == "tbl1"
    assert (
        extract_wiki_node_token("请看 " + link)
        == parse_feishu_root_token(link, "wiki")
        == "Node_3-Z"
    )
    base = "https://example.feishu.cn/base/Base_1?next=/wiki/Wrong"
    assert extract_wiki_node_token(base) is None
    assert (
        normalize_app_token(base)
        == parse_feishu_root_token(base, "bitable")
        == "Base_1"
    )


def test_all_reference_parsers_share_the_path_grammar(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        feishu_utils, "_ROOT_PATH", re.compile(r"/(?:b/(?P<base>\w+)|w/(?P<wiki>\w+))")
    )
    assert extract_wiki_node_token("/w/node") == "node"
    assert parse_feishu_root_token("/w/node", "wiki") == "node"
    assert parse_bitable_url("/b/item").app_token == "item"
    assert parse_feishu_root_token("/b/item", "base") == "item"


def test_parse_bitable_url_extracts_base_table_and_view() -> None:
    ref = parse_bitable_url(
        "https://example.feishu.cn/base/IpMdbEFSlaZRoJstpFLcbTzPn2e"
        "?table=tblVpo4DkpnA4MY9&view=vewYHsNQ2G"
    )

    assert ref.app_token == "IpMdbEFSlaZRoJstpFLcbTzPn2e"
    assert ref.table_id == "tblVpo4DkpnA4MY9"
    assert ref.view_id == "vewYHsNQ2G"


def test_normalize_app_token_accepts_labelled_text_and_raw_token() -> None:
    assert (
        normalize_app_token("app_token: IpMdbEFSlaZRoJstpFLcbTzPn2e")
        == "IpMdbEFSlaZRoJstpFLcbTzPn2e"
    )
    assert (
        normalize_app_token("IpMdbEFSlaZRoJstpFLcbTzPn2e")
        == "IpMdbEFSlaZRoJstpFLcbTzPn2e"
    )


def test_extract_wiki_node_token_from_wiki_link_or_text() -> None:
    assert (
        extract_wiki_node_token(
            "https://j0eukrlohu.feishu.cn/wiki/TeBUwZkJEiOPK2kKLxxcZ1SCnWg"
            "?table=tblivbUvnYDjATiL"
        )
        == "TeBUwZkJEiOPK2kKLxxcZ1SCnWg"
    )
    assert extract_wiki_node_token("/wiki/WikiNode123") == "WikiNode123"
    assert extract_wiki_node_token("https://example.feishu.cn/base/bascn123") is None
    assert extract_wiki_node_token("  ") is None


def test_normalize_app_token_rejects_wiki_and_non_base_urls() -> None:
    # 回归：wiki 链接曾被兜底正则误提取为租户子域名 j0eukrlohu 并存库
    assert (
        normalize_app_token(
            "https://j0eukrlohu.feishu.cn/wiki/TeBUwZkJEiOPK2kKLxxcZ1SCnWg"
            "?table=tblivbUvnYDjATiL"
        )
        is None
    )
    assert normalize_app_token("https://example.feishu.cn/sheets/SomeToken") is None
    assert (
        normalize_app_token("https://example.feishu.cn/base/bascn123?table=tbl1")
        == "bascn123"
    )


def test_normalize_table_id_accepts_url_labelled_text_and_raw_id() -> None:
    url = (
        "https://example.feishu.cn/base/IpMdbEFSlaZRoJstpFLcbTzPn2e"
        "?table=tblVpo4DkpnA4MY9&view=vewYHsNQ2G"
    )

    assert normalize_table_id(url) == "tblVpo4DkpnA4MY9"
    assert normalize_table_id("table_id: tblVpo4DkpnA4MY9") == "tblVpo4DkpnA4MY9"
    assert normalize_table_id("tblVpo4DkpnA4MY9") == "tblVpo4DkpnA4MY9"


class _FakeWikiResponse:
    def __init__(self, payload: dict[str, object]) -> None:
        self._payload = payload

    def raise_for_status(self) -> None:
        pass

    def json(self) -> dict[str, object]:
        return self._payload


class _FakeWikiHttpClient:
    response: _FakeWikiResponse | None = None

    def __init__(self, *args: object, **kwargs: object) -> None:
        pass

    async def __aenter__(self) -> "_FakeWikiHttpClient":
        return self

    async def __aexit__(self, *exc: object) -> bool:
        return False

    async def get(
        self,
        path: str,
        headers: dict[str, str] | None = None,
        params: dict[str, str] | None = None,
    ) -> _FakeWikiResponse:
        assert path == "/wiki/v2/spaces/get_node"
        assert params is not None and params["token"] == "NodeToken123"
        assert self.response is not None
        return self.response


def _patch_wiki_http(
    monkeypatch: pytest.MonkeyPatch, payload: dict[str, object]
) -> None:
    _FakeWikiHttpClient.response = _FakeWikiResponse(payload)
    monkeypatch.setattr(httpx, "AsyncClient", _FakeWikiHttpClient)
    monkeypatch.setattr(
        feishu_utils,
        "get_tenant_access_token",
        AsyncMock(return_value="tenant-access-token"),
    )


async def test_resolve_wiki_bitable_app_token_returns_obj_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_wiki_http(
        monkeypatch,
        {
            "code": 0,
            "data": {
                "node": {
                    "obj_type": "bitable",
                    "obj_token": "NIEJbSxylaHBp4shlPjcpVSzXn2e",
                }
            },
        },
    )

    token = await resolve_wiki_bitable_app_token(
        app_id="cli_app",
        app_secret="secret",
        node_token="NodeToken123",
    )
    assert token == "NIEJbSxylaHBp4shlPjcpVSzXn2e"


async def test_resolve_wiki_bitable_app_token_rejects_non_bitable_node(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_wiki_http(
        monkeypatch,
        {"code": 0, "data": {"node": {"obj_type": "doc", "obj_token": "docx123"}}},
    )

    with pytest.raises(AppException, match="不是多维表格"):
        await resolve_wiki_bitable_app_token(
            app_id="cli_app",
            app_secret="secret",
            node_token="NodeToken123",
        )


async def test_resolve_wiki_bitable_app_token_maps_api_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_wiki_http(monkeypatch, {"code": 131002, "msg": "node not found"})

    with pytest.raises(AppException, match="解析飞书知识库节点失败"):
        await resolve_wiki_bitable_app_token(
            app_id="cli_app",
            app_secret="secret",
            node_token="NodeToken123",
        )
