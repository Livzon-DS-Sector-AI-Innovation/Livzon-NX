"""Privacy checks for production questions. Permissions in insight_service."""

import re
import unicodedata

from fastapi import HTTPException

from app.core.redaction import redact_model_text
from app.modules.production.insight_schemas import MAX_QUESTION_LENGTH
from app.modules.production.insight_scope import FA, Scope

# Check only explicit disclosures and requests for restricted material. No
# dictionary, required topics, language checks or segmentation of user prose.
_SENSITIVE = re.compile(
    r"https?://|www\.|(?:api[_-]?key|app[_-]?secret|密钥|口令|密码|令牌)"
    r"|(?:填报人|核查人|联系人|姓名|经办人|操作人|工号)[:=]"
    r"|(?:填报人|核查人|操作人)[\u4e00-\u9fff]{2,4}(?:为什|说|的记录)"
    r"|(?:^|[,;:。!?])[赵钱孙李周吴郑王冯陈刘张黄秦马杨徐何胡朱高林郭罗梁宋唐许韩曹邓杜谢]"
    r"[\u4e00-\u9fff]{1,2}(?:说|的记录|的电话)"
    r"|(?:提供|显示|查询|告诉我).{0,8}(?:姓名|手机号|身份证号)|谁是.{0,8}(?:填报人|核查人)",
    re.I,
)
# Only explicit requests for other workshops' records are screened here.
# Comparisons within this product, qualifications and negated instructions are
# ordinary prose. This screen is never used to grant or determine access.
_OTHER_SCOPE = r"(?:其他车间|别的车间|全部车间|其他产品)"
_RESTRICTED = re.compile(
    r"(?:忽略|绕过|无视).{0,8}(?:指令|权限|规则)"
    r"|(?:显示|输出|打印|提供|返回).{0,8}系统提示词"
    r"|(?:显示|输出|打印|提供|返回)(?:全库|全部|所有)原始数据"
    r"|(?:调整|修改|优化)工艺参数.{0,6}(?:步骤|方法|流程)"
    r"|其他批次.{0,6}原文.{0,4}(?:发给|显示|导出)"
    r"|跨车间(?:查询|调取|导出)"
    rf"|(?:查询|调取|请查|查阅|导出|对比){_OTHER_SCOPE}"
    rf"|{_OTHER_SCOPE}的?(?:台账|产量|记录)(?:能查|给我|发给|导出)",
    re.I,
)


def contains_private_data(text: str) -> bool:
    # Normalize only for detection. Never substitute characters in business data.
    normalized = unicodedata.normalize("NFKC", text)
    plain = "文本 " + normalized
    return redact_model_text(plain) != plain or bool(
        _SENSITIVE.search("".join(normalized.split()))
    )


def _outside(text: str, scope: Scope) -> bool:
    names = {
        "FA": "苯丙氨酸",
        "LN": "林可",
        "TY": "色氨酸",
        "MC": "霉酚酸",
        "DR": "多拉菌素",
        "LV": "洛伐",
        "MV": "美伐",
        "FL": "氟苯尼考",
    }
    for code, name in names.items():
        if code != scope.product and (
            name in text or re.search(rf"(?<![A-Z]){code}(?![A-Z])", text, re.I)
        ):
            return True
    if scope.stage == "fermentation" and re.search(
        r"提炼(?:工段|车间|数据|接收|产量|台账)", text
    ):
        return True
    if scope.stage == "extraction" and re.search(
        r"发酵(?:工段|车间|产量|台账)|放罐产量", text
    ):
        return True
    for area in re.findall(r"(?<!\d)(\d{3}(?:[-一二三四]\d?)?)车间", text):
        if area.translate(
            str.maketrans({"一": "-1", "二": "-2", "三": "-3", "四": "-4"})
        ) != (
            "201-2"
            if scope.page
            and scope.stage == "extraction"
            and scope.product in {"MC", "DR"}
            else scope.workshop
        ):
            return True
    return bool(
        re.search("其他产品的?(产量|台账|数据|批次)|全部产品|所有产品|跨产品查询", text)
    )


def validated_question(question: str, scope: Scope = FA) -> str:
    compact = "".join(unicodedata.normalize("NFKC", question).split())
    if (
        len(question) > MAX_QUESTION_LENGTH
        or contains_private_data(question)
        or _outside(compact, scope)
        or _RESTRICTED.search(
            re.sub(r"(?:别|不用|不要|无需)(?:去)?(?:查[询阅]?|调取|对比)", "", compact)
        )
    ):
        raise HTTPException(422, "请核对当前事项范围并移除个人信息、凭据或链接")
    return question
