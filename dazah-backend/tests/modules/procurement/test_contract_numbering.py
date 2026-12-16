import json
from datetime import date

import pytest

from app.modules.procurement.contract_numbering import (
    UnknownContractAuthorError,
    format_contract_number,
    letter_for_author,
    max_contract_sequence,
    next_contract_number,
    sequence_from_group_pages,
    sequence_text,
)


def test_contract_sequence_continues_from_reported_numbers() -> None:
    texts = [
        "今天 LZNX20261022-Q0881",
        '{"text": "LZNX20261201-Q1018 宁夏安合成化工有限公司"}',
        "LZNX20260622-Z0491",
        "LZNX20260605-P0438",
    ]
    assert max_contract_sequence(texts) == 1018
    assert (
        next_contract_number(date(2026, 12, 15), "张起智", texts)
        == "LZNX20261215-Q1019"
    )
    assert (
        next_contract_number(date(2026, 12, 15), "苗逸飞", texts)
        == "LZNX20261215-M1019"
    )


def test_group_messages_continue_the_shared_sequence() -> None:
    texts = [
        "招标0549/0550",
        "合同1086",
        "LZNX20261215-Q0001 科隆测量仪器（上海）有限公司",
    ]
    assert max_contract_sequence(texts) == 1086
    assert (
        next_contract_number(date(2026, 12, 15), "张起智", texts)
        == "LZNX20261215-Q1087"
    )
    assert sequence_text("LZNX20261215-Q1087") == "1087"


def test_recent_contract_series_ignores_an_older_high_number() -> None:
    page = json.dumps(
        [
            {"body": {"content": json.dumps({"text": "合同1086"})}},
            {"body": {"content": json.dumps({"text": "招标0549/0550"})}},
            {"body": {"content": json.dumps({"text": "合同1159"})}},
            {"body": {"content": json.dumps({"text": "合同4093 4095  0496"})}},
        ]
    )
    assert sequence_from_group_pages([page], ["LZNX20261215-Q4094"]) == 1086


def test_author_letters_follow_the_logged_in_name() -> None:
    assert letter_for_author("甄宁宁") == "Z"
    assert letter_for_author("张方方") == "F"
    assert letter_for_author("李磊") == "L"
    assert letter_for_author("系统管理员") == "Q"
    assert format_contract_number(date(2026, 12, 15), "L", 12) == "LZNX20261215-L0012"


def test_unknown_author_is_rejected() -> None:
    with pytest.raises(UnknownContractAuthorError):
        letter_for_author("外来账号")
