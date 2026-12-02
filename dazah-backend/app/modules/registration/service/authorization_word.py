"""Read and render Word documents in the authorization workflow."""

import logging
import re
from bisect import bisect_right
from collections.abc import Iterator
from dataclasses import dataclass
from enum import StrEnum
from io import BytesIO
from itertools import accumulate
from pathlib import Path
from typing import BinaryIO
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile

from docx import Document
from docx.oxml.ns import nsmap, qn
from docx.table import Table, _Cell, _Row
from lxml import etree  # type: ignore[import-untyped]

logger = logging.getLogger(__name__)
_OLE_SIGNATURE = bytes.fromhex("d0cf11e0a1b11ae1")
_DOCUMENT_XML = "word/document.xml"
_WORD_NAMESPACES = (nsmap["w"], "http://purl.oclc.org/ooxml/wordprocessingml/main")
_TEXT_SPACE = qn("xml:space")


def _word_tags(*names: str) -> frozenset[str]:
    return frozenset(
        f"{{{namespace}}}{name}" for namespace in _WORD_NAMESPACES for name in names
    )


_DOCUMENT = _word_tags("document")
_PARAGRAPH = _word_tags("p")
_RUN = _word_tags("r")
_TEXT = _word_tags("t")
_RUN_TEXT_OR_PROPERTIES = _word_tags("t", "rPr")
_INLINE_BOUNDARIES = _word_tags(
    "p", "hyperlink", "fldSimple", "sdt", "ins", "del", "moveFrom", "moveTo",
)


class AuthorizationWordFormat(StrEnum):
    DOC = ".doc"
    DOCX = ".docx"


def detect_authorization_word_format(source: BinaryIO) -> AuthorizationWordFormat:
    if source.read(len(_OLE_SIGNATURE)) == _OLE_SIGNATURE:
        return AuthorizationWordFormat.DOC
    try:
        with ZipFile(source) as package:
            package.getinfo(_DOCUMENT_XML)
    except (BadZipFile, KeyError) as exc:
        raise ValueError("无法识别授权书的 Word 文件格式") from exc
    return AuthorizationWordFormat.DOCX


def _paragraph_text_groups(paragraph: etree._Element) -> Iterator[list[etree._Element]]:
    """Collect text that can be matched across runs within the same inline scope."""
    group: list[etree._Element] = []
    walk = etree.iterwalk(paragraph, events=("start", "end"))
    for event, element in walk:
        if element is paragraph:
            continue
        tag = element.tag
        if tag in _PARAGRAPH and event == "start":
            # A textbox can contain its own paragraphs, processed independently.
            walk.skip_subtree()
        parent = element.getparent()
        interrupts_run = (
            event == "start"
            and parent.tag in _RUN
            and tag not in _RUN_TEXT_OR_PROPERTIES
        )
        if tag in _INLINE_BOUNDARIES or interrupts_run:
            if group:
                yield group
                group = []
        elif event == "start" and tag in _TEXT and element.text:
            group.append(element)
    if group:
        yield group


def _write_word_text(node: etree._Element, text: str) -> None:
    node.text = text
    if text != text.strip():
        node.set(_TEXT_SPACE, "preserve")


def _replace_text_in_group(
    group: list[etree._Element], pattern: re.Pattern[str], replacement: str,
) -> bool:
    nodes = [node for node in group if node.text]
    parts = [node.text or "" for node in nodes]
    spans = [match.span() for match in pattern.finditer("".join(parts))]
    if not spans:
        return False
    offsets = list(accumulate(map(len, parts), initial=0))
    # Right-to-left edits keep the offsets of earlier matches valid.
    for start, stop in reversed(spans):
        first = bisect_right(offsets, start) - 1
        last = bisect_right(offsets, stop - 1) - 1
        head = (nodes[first].text or "")[:start - offsets[first]]
        tail = (nodes[last].text or "")[stop - offsets[last]:]
        if first == last:
            _write_word_text(nodes[first], head + replacement + tail)
        else:
            _write_word_text(nodes[first], head + replacement)
            for node in nodes[first + 1:last]:
                node.text = ""
            _write_word_text(nodes[last], tail)
    return True


def replace_authorization_docx_text(
    template: bytes, replacements: dict[str, str],
) -> bytes:
    """Apply ordered replacements to visible text in the main document part."""
    with ZipFile(BytesIO(template)) as package:
        document_xml = package.read(_DOCUMENT_XML)
        try:
            document_xml.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ValueError("模板文件编码错误：DOCX 正文必须使用 UTF-8") from exc

        parser = etree.XMLParser(
            encoding="UTF-8", resolve_entities=False, no_network=True,
        )
        try:
            root = etree.fromstring(document_xml, parser)
        except etree.XMLSyntaxError as exc:
            raise ValueError("授权书 DOCX 正文 XML 无效") from exc
        tree = root.getroottree()
        if root.tag not in _DOCUMENT or tree.docinfo.doctype:
            raise ValueError("授权书 DOCX 正文 XML 无效")

        rules = [(re.compile(re.escape(old)), new) for old, new in replacements.items()]
        matched: set[re.Pattern[str]] = set()
        for paragraph in root.iter(*_PARAGRAPH):
            for group in _paragraph_text_groups(paragraph):
                for pattern, new in rules:
                    if _replace_text_in_group(group, pattern, new):
                        matched.add(pattern)
        if missing := len(rules) - len(matched):
            logger.warning("授权书模板未找到 %d 条替换规则的原文本", missing)

        output = BytesIO()
        document_xml = etree.tostring(tree, encoding="UTF-8", xml_declaration=True)
        with ZipFile(output, "w", ZIP_DEFLATED) as result:
            for name in package.namelist():
                data = document_xml if name == _DOCUMENT_XML else package.read(name)
                result.writestr(name, data)
        return output.getvalue()


@dataclass(frozen=True, slots=True)
class AuthorizationWordTable:
    rows: list[list[str]]
    trailing_lines: list[str]
    grid_aligned: bool


def _read_grid_row(row: _Row) -> list[str]:
    values = [""] * row.grid_cols_before
    for cell in row._tr.tc_lst:
        # Leave merge continuations blank so the source row's positions stay visible.
        text = "" if cell.vMerge == "continue" else _Cell(cell, row.table).text
        values.append(text)
        values.extend([""] * (cell.grid_span - 1))
    values.extend([""] * row.grid_cols_after)
    return values


def read_authorization_docx(path: Path) -> AuthorizationWordTable:
    with path.open("rb") as package:
        document = Document(package)
    rows: list[list[str]] = []
    notes: list[str] = []
    for block in document.iter_inner_content():
        if isinstance(block, Table):
            for row in block.rows:
                values = _read_grid_row(row)
                if any(value.strip() for value in values):
                    rows.append(values)
        elif rows:
            notes.extend(block.text.splitlines())
    return AuthorizationWordTable(rows, notes, grid_aligned=True)
