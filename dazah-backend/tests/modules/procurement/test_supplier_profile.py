from io import BytesIO

from openpyxl import Workbook

from app.modules.procurement.service import _parse_supplier_table_file
from app.modules.procurement.supplier_profile import (
    alias_mapping,
    collapse_profiles,
    merge_profiles,
    profile_from_row,
    profile_is_complete,
)


def test_alias_mapping_reads_both_supplier_exports() -> None:
    bank_headers = [
        "供应商编码",
        "供应商全称",
        "供应商简称",
        "银行名称",
        "开户行名称",
        "银行账号",
        "账户名称",
        "银行行号",
        "银行省份",
        "银行城市",
    ]
    company_headers = [
        "登录用户名",
        "供应商编码",
        "供应商全称",
        "供应商简称",
        "统一社会信用代码",
        "经营模式",
        "注册地址",
        "营业范围",
    ]
    bank = alias_mapping(bank_headers)
    company = alias_mapping(company_headers)
    assert bank["开户行名称"] == "bank_branch_name"
    assert bank["银行账号"] == "bank_account"
    assert company["统一社会信用代码"] == "credit_code"
    assert company["营业范围"] == "business_scope"
    assert "登录用户名" not in company


def test_profiles_from_two_files_fill_each_others_gaps() -> None:
    bank_map = alias_mapping(["供应商编码", "供应商全称", "开户行名称", "银行账号"])
    company_map = alias_mapping(
        ["供应商编码", "供应商全称", "统一社会信用代码", "营业范围"]
    )
    bank_rows = [
        (
            2,
            {
                "供应商编码": "911121601",
                "供应商全称": "北京曌越东方科技有限公司",
                "开户行名称": "中国工商银行股份有限公司北京正阳门支行",
                "银行账号": "0200059309200062187",
            },
        )
    ]
    company_rows = [
        (
            2,
            {
                "供应商编码": "911121601",
                "供应商全称": "北京曌越东方科技有限公司",
                "统一社会信用代码": "91110000MA01234567",
                "营业范围": "设备销售",
            },
        )
    ]
    bank_profile = collapse_profiles(bank_rows, bank_map)[0]
    company_profile = collapse_profiles(company_rows, company_map)[0]
    merged = merge_profiles(bank_profile, company_profile, overwrite=True)
    assert merged["银行账号"] == "0200059309200062187"
    assert merged["统一社会信用代码"] == "91110000MA01234567"
    assert merged["营业范围"] == "设备销售"
    assert (
        profile_from_row(bank_rows[0][1], bank_map)["供应商全称"]
        == "北京曌越东方科技有限公司"
    )


def test_first_row_in_one_file_is_kept_when_a_later_row_repeats_the_code() -> None:
    mapping = alias_mapping(["供应商编码", "开户行名称"])
    rows = [
        (2, {"供应商编码": "A", "开户行名称": "新开户行"}),
        (3, {"供应商编码": "A", "开户行名称": "旧开户行"}),
    ]
    profiles = collapse_profiles(rows, mapping)
    assert len(profiles) == 1
    assert profiles[0]["开户行名称"] == "新开户行"


def test_incomplete_supplier_profiles_are_rejected() -> None:
    headers = ["业务负责人姓名", "业务负责人电话", "统一社会信用代码", "银行账号"]
    mapping = alias_mapping(headers)
    assert mapping["业务负责人姓名"] == "contact_name"
    assert mapping["业务负责人电话"] == "contact_phone"
    complete = profile_from_row(
        {
            "业务负责人姓名": "孙高凤",
            "业务负责人电话": "13800000000",
            "统一社会信用代码": "91340221MA2TBUE59B",
            "银行账号": "0200059309200062187",
        },
        mapping,
    )
    assert profile_is_complete(complete)
    assert complete["联系人"] == "孙高凤"
    assert complete["联系方式"] == "13800000000"
    missing_bank = dict(complete)
    missing_bank["银行账号"] = ""
    assert not profile_is_complete(missing_bank)
    missing_credit = dict(complete)
    missing_credit["统一社会信用代码"] = ""
    assert not profile_is_complete(missing_credit)


def test_supplier_workbook_reads_columns_past_a_narrow_dimension() -> None:
    workbook = Workbook()
    worksheet = workbook.active
    assert worksheet is not None
    worksheet.append(["供应商编码", "供应商全称", "营业范围"])
    worksheet.append(["S-1", "测试供应商", "化工产品销售"])
    output = BytesIO()
    workbook.save(output)
    columns, rows, _sheet = _parse_supplier_table_file(output.getvalue(), "供应商.xlsx")
    assert columns[:3] == ["供应商编码", "供应商全称", "营业范围"]
    assert rows[0][1]["营业范围"] == "化工产品销售"
