"""Readers for the files a widget or a user hands over: CSV, XLSX, DOCX, PDF and text."""

import csv
import datetime
import io
import json
import logging
import os
import posixpath
import re
import sys
import zipfile
from pathlib import Path
from types import ModuleType
from xml.etree import ElementTree

from .markup import html_parts, markdown_parts
from .numbers import day_first, is_missing, parse_date, parse_number
from .parts import Failure, Note, TextPart
from .tables import MAX_COLUMNS, Frame, from_matrix, looks_like_header

log = logging.getLogger("agent.data")

MAX_FILE_BYTES = 64 * 1024 * 1024  # their relay's own limit
MAX_UNZIPPED_BYTES = 200 * 1024 * 1024
MAX_ROWS_READ = 200_001  # one more than a table may hold, so that the excess is seen
MAX_PDF_PAGES = 1000
VENDOR = Path(__file__).resolve().parent.parent / "vendor"  # what ships with the server, see its README.md
_IMAGES = frozenset({"png", "jpg", "jpeg", "webp", "gif", "svg", "bmp", "tif", "tiff"})


def decode_text(data: bytes) -> str | None:
    """None for bytes that are not text."""
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", errors="replace")
    if b"\x00" in data[:8192]:
        return None
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


# ---------------------------------------------------------------- CSV


def _delimiter(text: str) -> str:
    lines = [line for line in text.split("\n", 30)[:20] if line.strip()]
    best, score = ",", 0.0
    for candidate in ",;\t|":
        counts = [len(next(csv.reader([line], delimiter=candidate))) - 1 for line in lines]
        if counts and counts[0]:
            agreeing = sum(count == counts[0] for count in counts) / len(counts)
            if agreeing * 1000 + counts[0] > score:
                best, score = candidate, agreeing * 1000 + counts[0]
    return best


def _grid_frame(rows: list[list], name: str | None = None) -> Frame | None:
    """A frame from the cells of a sheet or a delimited file; `name` is the sheet's."""
    rows = [row for row in rows if any(c not in (None, "") for c in row)]
    if not rows:
        return None
    # A title line above the table: one filled cell, and more in the line below.
    titles = []
    while len(rows) > 2 and sum(c not in (None, "") for c in rows[0]) == 1 < sum(
        c not in (None, "") for c in rows[1]
    ):
        titles.append(str(next(c for c in rows[0] if c not in (None, ""))))
        rows = rows[1:]
    if titles:
        title = ", ".join(titles)[:80]
        name = title if not name or re.fullmatch(r"Sheet\d+", name) else f"{name} ({title})"
    if len(rows) > 1 and looks_like_header(rows[0], rows[1:]):
        return from_matrix(rows[0], rows[1:], name)
    return from_matrix([], rows, name)


_DECIMAL_COMMA = re.compile(r"([+\-]?)(\d{1,3}(?:\.\d{3})+|\d+)(,\d+)?(\s?%)?")


def _decimal_commas(rows: list[list]):
    """A semicolon file writes "1.200,50": turn such columns into the usual form."""
    for index in range(max(map(len, rows), default=0)):
        cells = [row[index].strip() for row in rows[1:] if index < len(row) and not is_missing(row[index])]
        if not any("," in cell for cell in cells):
            continue
        if not all(_DECIMAL_COMMA.fullmatch(cell) for cell in cells):
            continue
        for row in rows[1:]:
            if index < len(row) and (match := _DECIMAL_COMMA.fullmatch(row[index].strip())):
                sign, whole, fraction, percent = match.groups()
                row[index] = sign + whole.replace(".", "") + (fraction or "").replace(",", ".") + (percent or "")


def csv_frame(text: str, name: str | None = None) -> Frame | None:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    delimiter = _delimiter(text)
    reader = csv.reader(io.StringIO(text), delimiter=delimiter, skipinitialspace=True)
    rows = []
    for row in reader:
        rows.append(row)
        if len(rows) > MAX_ROWS_READ:
            break
    if delimiter == ";":
        _decimal_commas(rows)
    return _grid_frame(rows, name)


def sniff_csv(text: str) -> Frame | None:
    """A table only when plain text is beyond doubt delimited data, not prose with commas."""
    lines = [line for line in text.strip().split("\n") if line.strip()]
    if len(lines) < 3:
        return None
    delimiter = _delimiter(text)
    try:
        rows = list(csv.reader(lines, delimiter=delimiter, skipinitialspace=True))
    except csv.Error:
        return None
    width = len(rows[0])
    if width < 2 or any(len(row) != width for row in rows):
        return None
    header = [cell.strip() for cell in rows[0]]
    if len(set(header)) != width or any(not h or len(h) > 40 or h.endswith(".") for h in header):
        return None
    if any(parse_number(h) for h in header):
        return None
    columns = [[row[i] for row in rows[1:] if not is_missing(row[i])] for i in range(width)]
    if not any(
        column and all(parse_number(v) or parse_date(v, day_first(column)) for v in column)
        for column in columns
    ):
        return None
    return from_matrix(header, rows[1:])


# ---------------------------------------------------------------- office files


def _open_zip(data: bytes) -> zipfile.ZipFile:
    archive = zipfile.ZipFile(io.BytesIO(data))
    if sum(info.file_size for info in archive.infolist()) > MAX_UNZIPPED_BYTES:
        raise ValueError("the file unpacks to more than 200 MB")
    return archive


def _xml(archive: zipfile.ZipFile, path: str):
    return ElementTree.fromstring(archive.read(path))


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _attr(element, name: str) -> str | None:
    """An attribute by its local name, whatever namespace it carries."""
    for key, value in element.attrib.items():
        if _local(key) == name:
            return value
    return None


def _column_index(reference: str) -> int:
    index = 0
    for letter in re.match(r"[A-Za-z]*", reference)[0].upper():
        index = index * 26 + ord(letter) - 64
    return index - 1


_DATE_FORMATS = frozenset(range(14, 23)) | frozenset(range(45, 48))


def _currency_text(code: str) -> str:
    """A number format with Excel's "[$€-407]" brackets replaced by the sign in them."""
    return re.sub(r"\[\$([^\-\]]*)(?:-[^\]]*)?\]", r"\1", code)


def _cell_formats(archive: zipfile.ZipFile) -> list[str]:
    """For each cell style: "date", "percent", a currency sign, or ""."""
    if "xl/styles.xml" not in archive.namelist():
        return []
    root = _xml(archive, "xl/styles.xml")
    codes = {
        int(_attr(e, "numFmtId")): _attr(e, "formatCode") or ""
        for e in root.iter()
        if _local(e.tag) == "numFmt"
    }
    styles = []
    for child in root:
        if _local(child.tag) != "cellXfs":
            continue
        for style in child:
            number = int(_attr(style, "numFmtId") or 0)
            code = codes.get(number, "")
            bare = re.sub(r'"[^"]*"|\\.|\[(?!\$)[^\]]*\]', "", code)
            kind = ""
            if number in _DATE_FORMATS or re.search(r"[ymdhs]", bare, re.IGNORECASE):
                kind = "date"
            elif number in (9, 10) or "%" in bare:
                kind = "percent"
            elif sign := re.search(r"[$€£¥]|CHF|GBP|EUR|USD|JPY", _currency_text(code)):
                kind = sign[0]
            styles.append(kind)
    return styles


def _excel_date(serial: float, epoch_1904: bool) -> str:
    epoch = datetime.datetime(1904, 1, 1) if epoch_1904 else datetime.datetime(1899, 12, 30)
    moment = epoch + datetime.timedelta(days=serial)
    moment = (moment + datetime.timedelta(microseconds=500_000)).replace(microsecond=0)
    if moment.time() == datetime.time():
        return moment.date().isoformat()
    return moment.isoformat()


def _sheet_rows(root, strings: list[str], styles: list[str], epoch_1904: bool):
    """The cells of one worksheet and the unit seen in each column."""
    rows, units = [], {}
    for row in (e for e in root.iter() if _local(e.tag) == "row"):
        line: list = []
        for cell in (c for c in row if _local(c.tag) == "c"):
            reference = _attr(cell, "r")
            index = _column_index(reference) if reference else len(line)
            if not 0 <= index < MAX_COLUMNS:
                continue
            kind = _attr(cell, "t") or "n"
            raw = next((c.text for c in cell if _local(c.tag) == "v"), None)
            value = None
            if kind == "inlineStr":
                value = "".join(t.text or "" for t in cell.iter() if _local(t.tag) == "t")
            elif raw is None:
                pass
            elif kind == "s":
                value = strings[int(raw)]
            elif kind == "b":
                value = raw == "1"
            elif kind in ("str", "d"):
                value = raw
            elif kind == "n":
                number = float(raw)
                style = int(_attr(cell, "s") or 0)
                shown = styles[style] if style < len(styles) else ""
                if shown == "date" and 0 < number < 2_958_466:
                    value = _excel_date(number, epoch_1904)
                elif shown == "percent":
                    value, units[index] = float(format(number * 100, ".15g")), "%"
                else:
                    value = int(number) if number.is_integer() and abs(number) < 1e15 else number
                    if shown and shown != "date":
                        units[index] = shown
            line.extend([None] * (index + 1 - len(line)))
            line[index] = value
        rows.append(line)
        if len(rows) > MAX_ROWS_READ:
            break
    return rows, units


def xlsx_parts(data: bytes) -> list:
    with _open_zip(data) as archive:
        names = set(archive.namelist())
        strings = []
        if "xl/sharedStrings.xml" in names:
            for item in _xml(archive, "xl/sharedStrings.xml"):
                # Phonetic guides (rPh) are not part of the value.
                pieces = []
                for child in item:
                    if _local(child.tag) == "t":
                        pieces.append(child.text or "")
                    elif _local(child.tag) == "r":
                        pieces.extend(t.text or "" for t in child if _local(t.tag) == "t")
                strings.append("".join(pieces))
        styles = _cell_formats(archive)
        book = _xml(archive, "xl/workbook.xml")
        epoch_1904 = any(
            _local(e.tag) == "workbookPr" and _attr(e, "date1904") in ("1", "true")
            for e in book.iter()
        )
        targets = {
            _attr(r, "Id"): _attr(r, "Target")
            for r in _xml(archive, "xl/_rels/workbook.xml.rels")
        }
        parts = []
        for sheet in (e for e in book.iter() if _local(e.tag) == "sheet"):
            relation = next(
                (v for k, v in sheet.attrib.items() if k.startswith("{") and _local(k) == "id"), None
            )
            target = targets.get(relation, "")
            path = target.lstrip("/") if target.startswith("/") else posixpath.join("xl", target)
            if path not in names:
                continue
            rows, units = _sheet_rows(_xml(archive, path), strings, styles, epoch_1904)
            if frame := _grid_frame(rows, _attr(sheet, "name")):
                for index, column in enumerate(frame.columns):
                    if column.numeric and index in units:
                        column.unit = units[index]
                        column.type = "number"
                parts.append(frame)
    return parts or [Note("the workbook has no filled cells")]


def _docx_text(element) -> str:
    pieces = []
    for node in element.iter():
        tag = _local(node.tag)
        if tag == "t":
            pieces.append(node.text or "")
        elif tag == "tab":
            pieces.append("\t")
        elif tag in ("br", "cr"):
            pieces.append("\n")
    return "".join(pieces)


def docx_parts(data: bytes) -> list:
    with _open_zip(data) as archive:
        root = _xml(archive, "word/document.xml")
    body = next((e for e in root if _local(e.tag) == "body"), root)
    lines, frames, heading = [], [], None
    for block in body:
        tag = _local(block.tag)
        if tag == "p":
            text = _docx_text(block).strip()
            if not text:
                continue
            style = next(
                (_attr(e, "val") or "" for e in block.iter() if _local(e.tag) == "pStyle"), ""
            )
            if style.lower().startswith(("heading", "title")):
                level = int(style[-1]) if style[-1:].isdigit() else 1
                heading = text
                text = "#" * min(level, 6) + " " + text
            lines.append(text)
        elif tag == "tbl":
            rows = [
                [_docx_text(cell).strip() for cell in row if _local(cell.tag) == "tc"]
                for row in block
                if _local(row.tag) == "tr"
            ]
            if len(rows) > 1 and max(map(len, rows)) > 1:
                frames.append(_grid_frame(rows, heading))
                lines.append("[table]")
            else:
                lines.extend("  ".join(row) for row in rows)
    parts: list = [frame for frame in frames if frame]
    if any(line != "[table]" for line in lines):
        parts.append(TextPart("\n\n".join(lines)))
    return parts or [Note("the document has no text")]


def pdf_reader() -> ModuleType | None:
    """`pypdf`: the image's own, else the one that ships with the server. None when neither can be loaded."""
    try:
        import pypdf
    except ImportError:
        if str(VENDOR) not in sys.path:
            sys.path.append(str(VENDOR))  # at the end: nothing of the image is hidden by it
        try:
            import pypdf
        except ImportError:
            return None
    return pypdf


def pdf_parts(data: bytes) -> list:
    """The text of a PDF. PDF_TEXT=off leaves PDFs unread."""
    if os.environ.get("PDF_TEXT", "").strip().lower() in ("0", "off", "false", "no"):
        return [Note("a PDF; reading PDF text is switched off on this server")]
    pypdf = pdf_reader()
    if pypdf is None:
        return [Note("a PDF; its text cannot be read here (the PDF reader is not installed)")]
    pages = []
    try:
        reader = pypdf.PdfReader(io.BytesIO(data))
        if reader.is_encrypted and not reader.decrypt(""):  # many are locked against changes only, and open without one
            return [Note("a PDF with a password; it cannot be read without it")]
        for number, page in enumerate(reader.pages[:MAX_PDF_PAGES], start=1):
            text = (page.extract_text() or "").strip()
            if text:
                pages.append((number, text))
        unread = len(reader.pages) - MAX_PDF_PAGES
    except Exception as error:  # what a damaged file raises is not of one kind
        log.info("a PDF could not be read: %s", type(error).__name__)
        return [Note("a PDF that cannot be read: it is damaged, or no PDF at all")]
    notes = [Note(f"the last {unread} pages of this PDF were not read")] if unread > 0 else []
    if not pages:
        return notes + [Note("no text was found in this PDF; it is probably a scan")]
    return [TextPart("\n\n".join(text for _, text in pages), pages=pages)] + notes


def extension_of(filename: str | None, url: str | None = None) -> str:
    for name in (filename, url.split("?")[0].split("#")[0] if url else None):
        if name and "." in name.rsplit("/", 1)[-1]:
            return name.rsplit(".", 1)[-1].lower()
    return ""


def read_file(data: bytes, extension: str) -> list:
    """The tables and texts of a file, by its extension."""
    extension = extension.lower().lstrip(".")
    if extension in _IMAGES:
        return [Note(f"an image ({extension}); it cannot be read as data")]
    if len(data) > MAX_FILE_BYTES:
        return [Failure("too_large", "the file is larger than 64 MB")]
    try:
        if extension in ("xlsx", "xlsm"):
            return xlsx_parts(data)
        if extension == "docx":
            return docx_parts(data)
        if extension == "pdf" or data.startswith(b"%PDF-"):
            return pdf_parts(data)
        text = decode_text(data)
        if text is None:
            return [Note(f"a {extension or 'binary'} file of a kind that cannot be read")]
        if extension in ("csv", "tsv"):
            frame = csv_frame(text)
            return [frame] if frame else [Note("an empty file")]
        if extension in ("html", "htm"):
            return html_parts(text)
        if extension == "json":
            try:
                value = json.loads(text)
            except ValueError:
                return [TextPart(text)]
            from .items import structured_parts  # items reads files too

            return structured_parts(value)
        return markdown_parts(text) or [Note("an empty file")]
    except Exception as error:  # a broken file must not break the run
        return [Failure("unreadable_file", f"the {extension or 'file'} could not be read: {error}")]
