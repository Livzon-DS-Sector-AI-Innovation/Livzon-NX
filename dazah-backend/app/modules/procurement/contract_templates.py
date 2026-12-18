"""采购设置里上传的合同 Word 模板。未上传时仍用程序自带模板。"""

from __future__ import annotations

import re
import tempfile
from dataclasses import dataclass
from datetime import datetime
from io import BytesIO
from pathlib import Path
from typing import Any
from zipfile import BadZipFile, ZipFile

from docx import Document

from app.core.config import get_settings
from app.modules.procurement.contract_generator import (
    CATEGORY_LABELS,
    TEMPLATE_DIR,
    TEMPLATE_FILES,
)
from app.modules.procurement.schemas import ContractCategory

_ANCHORS = {
    ContractCategory.raw_materials: "签订日期",
    ContractCategory.consumables: "签订日期",
    ContractCategory.hardware: "签订日期",
    ContractCategory.fixed_assets: "合同编号",
}


@dataclass(frozen=True)
class StoredContractTemplate:
    category: ContractCategory
    label: str
    uploaded: bool
    filename: str
    updated_at: datetime | None


def _directory() -> Path:
    directory = Path(get_settings().STORAGE_ROOT) / "procurement" / "contract-templates"
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def _stored_category(category: ContractCategory) -> ContractCategory:
    # 已经上传五金模板时，耗材共用这一份。没上传时仍用各自的内置模板。
    if category is ContractCategory.consumables:
        shared = _directory() / f"{ContractCategory.hardware.value}.docx"
        if shared.exists():
            return ContractCategory.hardware
    return category


def _template_path(category: ContractCategory) -> Path:
    category = _stored_category(category)
    return _directory() / f"{category.value}.docx"


def _name_path(category: ContractCategory) -> Path:
    category = _stored_category(category)
    return _directory() / f"{category.value}.filename"


def bundled_template_bytes(category: ContractCategory) -> bytes:
    path = TEMPLATE_DIR / TEMPLATE_FILES[category]
    if not path.exists():
        raise FileNotFoundError(f"合同模板不存在：{path.name}")
    return path.read_bytes()


def template_bytes(category: ContractCategory) -> bytes:
    uploaded = _template_path(category)
    if uploaded.exists():
        return uploaded.read_bytes()
    return bundled_template_bytes(category)


def list_contract_templates() -> list[StoredContractTemplate]:
    items: list[StoredContractTemplate] = []
    for category, label in CATEGORY_LABELS.items():
        path = _template_path(category)
        uploaded = path.exists()
        filename = ""
        updated_at = None
        if uploaded:
            name_file = _name_path(category)
            filename = (
                name_file.read_text(encoding="utf-8")
                if name_file.exists()
                else path.name
            )
            updated_at = datetime.fromtimestamp(path.stat().st_mtime).astimezone()
        items.append(
            StoredContractTemplate(
                category=category,
                label=label,
                uploaded=uploaded,
                filename=filename,
                updated_at=updated_at,
            )
        )
    return items


def _is_docx(content: bytes) -> bool:
    try:
        with ZipFile(BytesIO(content)) as archive:
            return "word/document.xml" in archive.namelist()
    except BadZipFile:
        return False


def _is_legacy_doc(content: bytes, filename: str) -> bool:
    if content.startswith(b"\xd0\xcf\x11\xe0"):
        return True
    return Path(filename).suffix.lower() == ".doc"


def _document_text(document: Any) -> str:
    parts = [paragraph.text for paragraph in document.paragraphs]
    for table in document.tables:
        for row in table.rows:
            for cell in row.cells:
                parts.append(cell.text)
    return "\n".join(parts)


def _convert_with_word(content: bytes) -> bytes:
    import win32com.client  # type: ignore[import-untyped]

    with tempfile.TemporaryDirectory() as folder:
        source = Path(folder) / "template.doc"
        target = Path(folder) / "template.docx"
        source.write_bytes(content)
        application = win32com.client.DispatchEx("Word.Application")
        application.Visible = False
        application.DisplayAlerts = 0
        document = None
        try:
            document = application.Documents.Open(
                str(source),
                ConfirmConversions=False,
                ReadOnly=True,
                AddToRecentFiles=False,
            )
            document.SaveAs(str(target), FileFormat=12)
        finally:
            if document is not None:
                document.Close(False)
            application.Quit()
        if not target.exists():
            raise RuntimeError("Word 没有生成 docx")
        return target.read_bytes()


def _convert_with_soffice(content: bytes) -> bytes:
    import shutil
    import subprocess

    soffice = shutil.which("soffice")
    if not soffice:
        raise RuntimeError("未安装 LibreOffice")
    with tempfile.TemporaryDirectory() as folder:
        source = Path(folder) / "template.doc"
        source.write_bytes(content)
        subprocess.run(
            [
                soffice,
                "--headless",
                "--convert-to",
                "docx",
                "--outdir",
                folder,
                str(source),
            ],
            check=True,
            timeout=60,
            capture_output=True,
        )
        target = Path(folder) / "template.docx"
        if not target.exists():
            raise RuntimeError("LibreOffice 没有生成 docx")
        return target.read_bytes()


def to_docx_bytes(content: bytes, filename: str) -> bytes:
    if _is_docx(content):
        return content
    if not _is_legacy_doc(content, filename):
        raise ValueError("请上传 doc 或 docx 合同模板")
    for converter in (_convert_with_word, _convert_with_soffice):
        try:
            converted = converter(content)
        except Exception:
            continue
        if _is_docx(converted):
            return converted
    raise ValueError(
        "doc 模板转成 docx 失败。请确认本机可以打开 WPS 或 Word，或先另存为 docx。"
    )


def save_contract_template(
    category: ContractCategory,
    content: bytes,
    filename: str,
) -> int:
    if not content:
        raise ValueError("上传的合同模板是空文件")
    docx_content = to_docx_bytes(content, filename)
    document = Document(BytesIO(docx_content))
    anchor = _ANCHORS[category]
    if anchor not in _document_text(document):
        label = CATEGORY_LABELS[category]
        raise ValueError(f"模板里没有「{anchor}」，请确认是{label}合同")
    layout = parse_template_document(document)
    path = _template_path(category)
    path.write_bytes(docx_content)
    stored_name = Path(filename).name or f"{category.value}.docx"
    _name_path(category).write_text(stored_name, encoding="utf-8")
    return int(layout["fill_count"])


def template_layout(category: ContractCategory) -> dict[str, Any]:
    uploaded = _template_path(category).exists()
    content = template_bytes(category)
    layout = parse_template_docx(content)
    layout["source"] = "uploaded" if uploaded else "bundled"
    if uploaded and _name_path(category).exists():
        layout["filename"] = _name_path(category).read_text(encoding="utf-8")
    else:
        layout["filename"] = TEMPLATE_FILES[category]
    return layout


def _paragraph_align(paragraph: Any) -> str:
    from docx.oxml.ns import qn

    properties = paragraph._p.pPr
    if properties is None:
        return "left"
    node = properties.find(qn("w:jc"))
    if node is None:
        return "left"
    value = (node.get(qn("w:val")) or "").lower()
    if value == "center":
        return "center"
    if value == "right":
        return "right"
    return "left"


def parse_template_docx(content: bytes) -> dict[str, Any]:
    return parse_template_document(Document(BytesIO(content)))


def parse_template_document(document: Any) -> dict[str, Any]:
    from docx.oxml.ns import qn
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    blocks: list[dict[str, Any]] = []
    for child in document.element.body.iterchildren():
        if child.tag == qn("w:p"):
            paragraph = Paragraph(child, document)
            parts = _bind_paragraph(paragraph)
            if not _parts_text(parts).strip():
                continue
            blocks.append(
                {
                    "type": "paragraph",
                    "align": _paragraph_align(paragraph),
                    "parts": parts,
                }
            )
        elif child.tag == qn("w:tbl"):
            blocks.append(_table_block(Table(child, document)))
    _place_item_title(blocks)
    slot = 0
    item_slot_start = None
    item_slot_count = 0
    for block in blocks:
        groups = (
            [block["parts"]]
            if block["type"] == "paragraph"
            else [cell["parts"] for row in block["rows"] for cell in row["cells"]]
        )
        for parts in groups:
            for part in parts:
                if not part.get("fill"):
                    continue
                part["slot"] = slot
                if part.get("item") and item_slot_start is None:
                    item_slot_start = slot
                if part.get("item"):
                    item_slot_count += 1
                slot += 1
    return {
        "blocks": blocks,
        "fill_count": slot,
        "item_slot_start": item_slot_start if item_slot_start is not None else -1,
        "item_slot_count": item_slot_count,
    }


_LABELS = (
    ("纳税人识别号：", "seller_tax"),
    ("纳税人识别号:", "seller_tax"),
    ("开户银行：", "seller_bank"),
    ("开户银行:", "seller_bank"),
    ("开户行：", "seller_bank"),
    ("开户行:", "seller_bank"),
    ("卖方：", "seller_name"),
    ("名称：", "seller_name"),
    ("名称:", "seller_name"),
    ("地址：", "seller_address"),
    ("地址:", "seller_address"),
    ("电话：", "seller_phone"),
    ("电话:", "seller_phone"),
    ("账号：", "seller_account"),
    ("帐号：", "seller_account"),
    ("账号:", "seller_account"),
    ("帐号:", "seller_account"),
)
_RATIO_RE = re.compile(r"\d+(?:\.\d+)?%")
_NUMBER = re.compile(r"\d+(?:\.\d+)?")
_MONEY_RE = re.compile(r"^\d+(?:\.\d+)?$")


def _bind_amounts(parts: list[dict[str, Any]]) -> None:
    indexes = [
        index
        for index, part in enumerate(parts)
        if part.get("fill") and "bind" not in part and _is_amountish(str(part["text"]))
    ]
    cursor = 0
    while cursor < len(indexes):
        pair = indexes[cursor : cursor + 2]
        after_at = pair[-1] + 1
        if cursor + 2 < len(indexes):
            next_fill = indexes[cursor + 2]
        else:
            next_fill = len(parts)
        after = "".join(
            str(parts[index]["text"]) for index in range(after_at, next_fill)
        )
        before_at = 0 if cursor == 0 else indexes[cursor - 1] + 1
        before = "".join(
            str(parts[index]["text"]) for index in range(before_at, pair[0])
        )
        kind = _amount_kind(after) or _amount_kind(before) or "gross"
        for index in pair:
            token = str(parts[index]["text"]).strip().replace(",", "")
            side = "lower" if _MONEY_RE.fullmatch(token) else "upper"
            parts[index]["bind"] = f"{kind}_{side}"
        cursor += 2


def _amount_kind(window: str) -> str | None:
    marks: list[tuple[int, str]] = []
    for label, kind in (
        ("不含税", "net"),
        ("无税", "net"),
        ("税额", "tax"),
        ("含税", "gross"),
    ):
        start = 0
        while True:
            found = window.find(label, start)
            if found < 0:
                break
            if label == "含税" and found > 0 and window[found - 1] == "不":
                start = found + len(label)
                continue
            marks.append((found, kind))
            start = found + len(label)
    if not marks:
        return None
    return max(marks)[1]


def _is_amountish(text: str) -> bool:
    token = text.strip().replace(",", "").replace("，", "")
    if _MONEY_RE.fullmatch(token):
        return True
    return any(word in token for word in ("元", "角", "分", "佰", "仟", "万"))


def _is_red_color(value: str) -> bool:
    token = value.strip().upper()
    if token in {"FF0000", "C00000"}:
        return True
    if len(token) != 6 or any(char not in "0123456789ABCDEF" for char in token):
        return False
    red = int(token[0:2], 16)
    green = int(token[2:4], 16)
    blue = int(token[4:6], 16)
    return red >= 180 and green <= 100 and blue <= 100


def _is_highlighted_run(run: Any) -> bool:
    from docx.oxml.ns import qn

    rpr = run._element.rPr
    if rpr is None:
        return False
    highlight = rpr.find(qn("w:highlight"))
    if highlight is not None and (highlight.get(qn("w:val")) or "").lower() == "red":
        return True
    shading = rpr.find(qn("w:shd"))
    if shading is not None and _is_red_color(shading.get(qn("w:fill")) or ""):
        return True
    color = rpr.find(qn("w:color"))
    if color is None:
        return False
    return _is_red_color(color.get(qn("w:val")) or "")


def _parts_of(paragraph: Any) -> list[dict[str, Any]]:
    parts: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for run in paragraph.runs:
        fill = _is_highlighted_run(run)
        if current is not None and current["fill"] == fill:
            current["text"] += run.text
            continue
        current = {"text": run.text, "fill": fill}
        parts.append(current)
    return [part for part in parts if part["text"]]


_ORDER_LABEL = re.compile(r"订单号\s*[:：]")


def _split_order_values(parts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    expanded: list[dict[str, Any]] = []
    for part in parts:
        text = str(part.get("text") or "")
        match = _ORDER_LABEL.search(text)
        if part.get("fill") or match is None or not text[match.end() :].strip():
            expanded.append(part)
            continue
        if match.start():
            expanded.append({"text": text[: match.start()], "fill": False})
        expanded.append({"text": text[match.start() : match.end()], "fill": False})
        expanded.append(
            {"text": text[match.end() :], "fill": True, "bind": "order_number"}
        )
    return expanded


def _bind_paragraph(paragraph: Any) -> list[dict[str, Any]]:
    parts = _split_order_values(_expand_parts(_parts_of(paragraph)))
    _bind_loose(parts, paragraph.text or "")
    return parts


_MARKERS = (
    "纳税人识别号：",
    "统一社会信用代码：",
    "税务登记号：",
    "（必须盖公章或合同章）",
    "(必须盖章)：",
    "(必须盖章)",
    "签约代表：",
    "开户银行：",
    "开户行：",
    "代表人：",
    "收合同邮箱：",
    "名称：",
    "卖方：",
    "地址：",
    "电话：",
    "账号：",
    "帐号：",
    "帐 号：",
    "邮编：",
    "传真：",
    "邮箱：",
    "手机：",
)
_STRUCTURE_WORDS = (
    "大写",
    "小写",
    "含税",
    "不含税",
    "无税",
    "税额",
    "合同总价",
    "合同金额",
    "增值税",
)
_UPPER_MONEY = re.compile(r"[零壹贰叁肆伍陆柒捌玖拾佰仟万亿元角分整]{2,}")


def _pieces_from_highlight(text: str) -> list[dict[str, Any]]:
    marked = _split_markers(text)
    if marked is not None:
        return marked
    if any(word in text for word in _STRUCTURE_WORDS) and (
        _UPPER_MONEY.search(text) or _significant_number(text)
    ):
        return _split_figures(text)
    if _label_only(text):
        return [{"text": text, "fill": False}, {"text": "", "fill": True}]
    return [{"text": text, "fill": True}]


def _split_markers(text: str) -> list[dict[str, Any]] | None:
    found: list[tuple[int, int, str]] = []
    for label in _MARKERS:
        start = 0
        while True:
            at = text.find(label, start)
            if at < 0:
                break
            found.append((at, at + len(label), label))
            start = at + len(label)
    if not found:
        return None
    found.sort()
    pieces: list[dict[str, Any]] = []
    cursor = 0
    for start, end, label in found:
        if start < cursor:
            continue
        if start > cursor:
            gap = text[cursor:start]
            pieces.append({"text": gap, "fill": bool(gap.strip())})
        pieces.append({"text": label, "fill": False})
        cursor = end
    if cursor < len(text):
        rest = text[cursor:]
        pieces.append({"text": rest, "fill": bool(rest.strip())})
    return pieces


def _split_figures(text: str) -> list[dict[str, Any]]:
    spans = [(item.start(), item.end()) for item in _UPPER_MONEY.finditer(text)]
    for item in _NUMBER.finditer(text):
        if _tax_rate_number(text, item.start(), item.end()):
            continue
        spans.append((item.start(), item.end()))
    spans.sort()
    pieces: list[dict[str, Any]] = []
    cursor = 0
    for start, end in spans:
        if start < cursor:
            continue
        if start > cursor:
            pieces.append({"text": text[cursor:start], "fill": False})
        pieces.append({"text": text[start:end], "fill": True})
        cursor = end
    if cursor < len(text):
        pieces.append({"text": text[cursor:], "fill": False})
    return [piece for piece in pieces if piece["text"] or piece["fill"]]


def _label_only(text: str) -> bool:
    if not any(word in text for word in _STRUCTURE_WORDS):
        return False
    return _UPPER_MONEY.search(text) is None and not _significant_number(text)


def _significant_number(text: str) -> bool:
    return any(
        not _tax_rate_number(text, item.start(), item.end())
        for item in _NUMBER.finditer(text)
    )


def _tax_rate_number(text: str, start: int, end: int) -> bool:
    before = text[start - 1 : start]
    after = text[end : end + 1]
    return before == "含" and after == "%"


def _expand_parts(parts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    expanded: list[dict[str, Any]] = []
    for part in parts:
        if not part["fill"]:
            expanded.append(part)
            continue
        expanded.extend(_pieces_from_highlight(str(part["text"])))
    return expanded


def _label_pieces(text: str) -> list[dict[str, Any]] | None:
    stripped = text.strip()
    for label, bind in _LABELS:
        if not stripped.startswith(label):
            continue
        index = text.find(label)
        return [
            {"text": text[: index + len(label)], "fill": False},
            {"text": text[index + len(label) :], "fill": True, "bind": bind},
        ]
    return None


def _seller_sign_pieces(text: str) -> list[dict[str, Any]] | None:
    name = re.search(r"卖方：(.*?)（", text)
    address = re.search(r"地址：(.*?)电话：", text)
    phone = re.search(r"电话：(.*)", text)
    if name is None or address is None or phone is None:
        return None
    address_at = text.find("地址：")
    pieces: list[dict[str, Any]] = [
        {"text": "卖方：", "fill": False},
        {"text": name.group(1), "fill": True, "bind": "seller_name"},
        {"text": text[name.end() - 1 : address_at], "fill": False},
        {"text": "地址：", "fill": False},
        {"text": address.group(1), "fill": True, "bind": "seller_address"},
        {"text": "电话：", "fill": False},
        {"text": phone.group(1), "fill": True, "bind": "seller_phone"},
    ]
    return [piece for piece in pieces if piece["text"]]


def _bind_loose(parts: list[dict[str, Any]], paragraph_text: str) -> None:
    if "大写" in paragraph_text and "小写" in paragraph_text:
        _bind_amounts(parts)
    before = ""
    for part in parts:
        if part["fill"] and "bind" not in part:
            bind = _bind_name(before, str(part["text"]), paragraph_text)
            if bind:
                part["bind"] = bind
        before += str(part["text"])


def _bind_name(before: str, sample: str, paragraph: str) -> str | None:
    token = sample.strip()
    tail = before[-40:]
    if "合同编号" in tail:
        return "contract_number"
    if "签订日期" in tail:
        return "sign_date"
    if tail.rstrip().endswith("名称：") or tail.rstrip().endswith("卖方："):
        return "seller_name"
    if "纳税人识别号" in tail or "统一社会信用代码" in tail or "税务登记号" in tail:
        return "seller_tax"
    if "开户行" in tail or "开户银行" in tail:
        return "seller_bank"
    if tail.rstrip().endswith("地址："):
        return "seller_address"
    if tail.rstrip().endswith("电话："):
        return "seller_phone"
    if "账号" in tail or "帐号" in tail:
        return "seller_account"
    if "最迟交货日期" in tail or ("交货日期" in tail and "逾期" not in tail):
        return "delivery"
    if "附上以下资料" in before:
        return "attachments"
    if "全新" in paragraph and "提供" in token:
        return "origin"
    if "逾期" in tail and token.isdigit():
        return "overdue_days"
    if token and any(word in token for word in ("电汇", "承兑", "转账", "汇款")):
        return "pay_method"
    if "预付款" in paragraph and _MONEY_RE.fullmatch(token):
        return "prepay_amount"
    if "预付款" in paragraph and _RATIO_RE.fullmatch(token):
        return "prepay_ratio"
    if "验收" in paragraph and _MONEY_RE.fullmatch(token):
        return "acceptance_amount"
    if "支付至合同总价" in paragraph and (
        _RATIO_RE.fullmatch(token) or token.endswith("%")
    ):
        return "acceptance_ratio"
    if "质保金" in paragraph and ("%" in token or "金额" in token):
        return "warranty_bundle"
    if ("付款方式" in tail or "付款期限" in tail) and len(token) > 4:
        return "payment"
    return None


def _table_block(table: Any) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    for row in table.rows:
        cells: list[dict[str, Any]] = []
        index = 0
        raw = row.cells
        while index < len(raw):
            cell = raw[index]
            span = 1
            while index + span < len(raw) and raw[index + span]._tc is cell._tc:
                span += 1
            parts: list[dict[str, Any]] = []
            for paragraph_index, paragraph in enumerate(cell.paragraphs):
                if paragraph_index:
                    parts.append({"text": "\n", "fill": False})
                parts.extend(_bind_paragraph(paragraph))
            cells.append({"span": span, "parts": parts})
            index += span
        rows.append({"cells": cells})
    header = _row_text(rows[0]) if rows else ""
    kind = "plain"
    if any(name in header for name in ("产品名称", "商品名称", "物品名称", "物料编码")):
        kind = "items"
        _mark_item_table(rows)
    return {
        "type": "table",
        "kind": kind,
        "rows": rows,
        "widths": _grid_percents(table),
    }


def _grid_percents(table: Any) -> list[float]:
    from docx.oxml.ns import qn

    grid = table._tbl.tblGrid
    if grid is None:
        return []
    widths = [int(col.get(qn("w:w")) or 0) for col in grid.findall(qn("w:gridCol"))]
    total = sum(widths)
    if total <= 0:
        return []
    return [round(width * 100 / total, 2) for width in widths]


def _mark_item_table(rows: list[dict[str, Any]]) -> None:
    for cell in rows[0]["cells"]:
        for part in cell["parts"]:
            part["fill"] = False
    headers = [_column_field(_parts_text(cell["parts"])) for cell in rows[0]["cells"]]
    for row in rows[1:]:
        if _is_total_row(row):
            for cell in row["cells"]:
                _bind_amounts(cell["parts"])
            _bind_summary_blanks(row)
            continue
        for cell, field in zip(row["cells"], headers, strict=False):
            fills = [part for part in cell["parts"] if part.get("fill")]
            if fills:
                if field:
                    fills[-1]["field"] = field
                for part in fills:
                    part["item"] = True
                continue
            if not field:
                continue
            cell["parts"].append(
                {"text": "", "fill": True, "field": field, "item": True}
            )


def _column_field(header: str) -> str:
    text = re.sub(r"\s+", "", header)
    if "序号" in text:
        return "index"
    if "编码" in text:
        return "code"
    if "名称" in text:
        return "name"
    if "规格" in text:
        return "spec"
    if "供货" in text or "生产单位" in text:
        return "maker"
    if "部门" in text:
        return "department"
    if text == "单位" or "计量单位" in text:
        return "unit"
    if "数量" in text:
        return "qty"
    if "单价" in text:
        return "price"
    if "总价" in text or "总金额" in text:
        return "amount"
    if "备注" in text:
        return "remarks"
    return ""


def _bind_summary_blanks(row: dict[str, Any]) -> None:
    row_text = _row_text(row)
    if "不含税" in row_text:
        kind = "net"
    elif "税额" in row_text:
        kind = "tax"
    else:
        kind = "gross"
    for cell in row["cells"]:
        text = _parts_text(cell["parts"])
        upper = "大写" in text
        lower = "小写" in text
        if upper == lower:
            for part in cell["parts"]:
                if part.get("fill") and not str(part.get("text") or "").strip():
                    part["fill"] = False
            continue
        side = "upper" if upper else "lower"
        for part in cell["parts"]:
            if part.get("fill") and not part.get("bind"):
                part["bind"] = f"{kind}_{side}"


def _is_total_row(row: dict[str, Any]) -> bool:
    text = _row_text(row)
    markers = ("大写", "不含税", "税额", "合同总价", "合同金额")
    return any(word in text for word in markers)


def _place_item_title(blocks: list[dict[str, Any]]) -> None:
    index = 0
    while index < len(blocks) - 1:
        current = blocks[index]
        nxt = blocks[index + 1]
        if current.get("type") == "table" and current.get("kind") == "items":
            text = _parts_text(nxt.get("parts", [])).strip()
            if text.startswith(("一", "二", "三")) and len(text) <= 20:
                blocks[index], blocks[index + 1] = nxt, current
        index += 1


def _count_fills(block: dict[str, Any]) -> int:
    if block["type"] == "paragraph":
        return sum(1 for part in block["parts"] if part.get("fill"))
    total = 0
    for row in block["rows"]:
        for cell in row["cells"]:
            total += sum(1 for part in cell["parts"] if part.get("fill"))
    return total


def _parts_text(parts: list[dict[str, Any]]) -> str:
    return "".join(str(part.get("text", "")) for part in parts)


def _row_text(row: dict[str, Any]) -> str:
    return "".join(_parts_text(cell["parts"]) for cell in row["cells"])


def apply_table_widths(document: Any, percents: list[float]) -> None:
    from docx.oxml.ns import qn
    from docx.table import Table

    if not percents:
        return
    for child in document.element.body.iterchildren():
        if child.tag != qn("w:tbl"):
            continue
        table = Table(child, document)
        if not table.rows:
            continue
        header = "".join(cell.text for cell in table.rows[0].cells)
        if not any(
            name in header for name in ("产品名称", "商品名称", "物品名称", "物料编码")
        ):
            continue
        grid = table._tbl.tblGrid
        if grid is None:
            return
        columns = grid.findall(qn("w:gridCol"))
        if len(columns) != len(percents):
            return
        current = sum(int(col.get(qn("w:w")) or 0) for col in columns) or 9000
        whole = sum(percents) or 100
        sized = [max(240, round(current * pct / whole)) for pct in percents]
        for column, width in zip(columns, sized, strict=False):
            column.set(qn("w:w"), str(width))
        for row in table.rows[:2]:
            for cell, width in zip(_unique_cells(row), sized, strict=False):
                _set_cell_width(cell, width)
        if len(table.rows) > 2:
            _set_cell_width(_unique_cells(table.rows[2])[0], sum(sized))
        return


def _set_cell_width(cell: Any, width: int) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    properties = cell._tc.get_or_add_tcPr()
    node = properties.find(qn("w:tcW"))
    if node is None:
        node = OxmlElement("w:tcW")
        properties.append(node)
    node.set(qn("w:w"), str(width))
    node.set(qn("w:type"), "dxa")


def apply_highlight_fills(
    document: Any,
    values: list[str],
    *,
    contract_number: str = "",
) -> None:
    from docx.oxml.ns import qn
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    info = parse_template_document(document)
    extra = 0
    item_count = int(info["item_slot_count"])
    if item_count and len(values) > int(info["fill_count"]):
        extra = (len(values) - int(info["fill_count"])) // item_count
    if extra:
        _insert_item_rows(document, extra)
    cursor = iter(values)
    number = ""
    if contract_number and contract_number != "待分配":
        number = contract_number
    for child in document.element.body.iterchildren():
        if child.tag == qn("w:p"):
            _write_paragraph(Paragraph(child, document), False, cursor, number)
        elif child.tag == qn("w:tbl"):
            _write_table(Table(child, document), cursor, number)


def _insert_item_rows(document: Any, extra: int) -> None:
    from copy import deepcopy

    from docx.oxml.ns import qn
    from docx.table import Table

    for child in document.element.body.iterchildren():
        if child.tag != qn("w:tbl"):
            continue
        table = Table(child, document)
        if len(table.rows) < 2:
            continue
        header = "".join(cell.text for cell in table.rows[0].cells)
        if not any(
            name in header for name in ("产品名称", "商品名称", "物品名称", "物料编码")
        ):
            continue
        anchor = table.rows[1]._tr
        for _ in range(extra):
            clone = deepcopy(anchor)
            anchor.addnext(clone)
            anchor = clone
        return


def _write_table(table: Any, cursor: Any, contract_number: str) -> None:
    if not table.rows:
        return
    header = "".join(cell.text for cell in table.rows[0].cells)
    items = any(
        name in header for name in ("产品名称", "商品名称", "物品名称", "物料编码")
    )
    for row_index, row in enumerate(table.rows):
        total = any(
            word in "".join(cell.text for cell in row.cells)
            for word in ("大写", "不含税", "税额", "合同总价", "合同金额")
        )
        for cell in _unique_cells(row):
            highlighted = any(
                _is_highlighted_run(run)
                for paragraph in cell.paragraphs
                for run in paragraph.runs
            )
            if items and row_index == 0:
                continue
            if highlighted:
                for paragraph in cell.paragraphs:
                    _write_paragraph(paragraph, False, cursor, contract_number)
                continue
            if items and not total:
                value = str(next(cursor, ""))
                _set_cell_plain(cell, value)


def _set_cell_plain(cell: Any, text: str) -> None:
    paragraph = cell.paragraphs[0]
    _set_paragraph_plain(paragraph, text)
    for extra in cell.paragraphs[1:]:
        _set_paragraph_plain(extra, "")


def _unique_cells(row: Any) -> list[Any]:
    cells = []
    index = 0
    raw = row.cells
    while index < len(raw):
        cell = raw[index]
        span = 1
        while index + span < len(raw) and raw[index + span]._tc is cell._tc:
            span += 1
        cells.append(cell)
        index += span
    return cells


def _write_paragraph(
    paragraph: Any,
    header: bool,
    cursor: Any,
    contract_number: str,
) -> None:
    if header or not paragraph.text:
        return
    parts = _bind_paragraph(paragraph)
    if not any(part.get("fill") for part in parts):
        return
    chunks: list[str] = []
    for part in parts:
        if not part.get("fill"):
            chunks.append(str(part.get("text", "")))
            continue
        value = str(next(cursor, ""))
        if (
            not value.strip()
            and part.get("bind") == "contract_number"
            and contract_number
        ):
            value = contract_number
        chunks.append(value)
    _set_paragraph_plain(paragraph, "".join(chunks))


def _set_paragraph_plain(paragraph: Any, text: str) -> None:
    from docx.oxml.ns import qn

    runs = list(paragraph.runs)
    if not runs:
        if text:
            paragraph.add_run(text)
        return
    runs[0].text = text
    rpr = runs[0]._element.rPr
    if rpr is not None:
        highlight = rpr.find(qn("w:highlight"))
        if highlight is not None:
            rpr.remove(highlight)
        color = rpr.find(qn("w:color"))
        if color is not None:
            color.set(qn("w:val"), "000000")
    for run in runs[1:]:
        run.text = ""
