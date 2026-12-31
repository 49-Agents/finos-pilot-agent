"""Files handed over by a widget or a user: CSV, XLSX, DOCX, PDF, text."""

import base64
import io
import pathlib
import sys
import types
import unittest
import zipfile
from unittest import mock
from xml.sax.saxutils import escape

from server.data import ChatData, files
from server.data.files import MAX_FILE_BYTES, csv_frame, extension_of, read_file
from server.data.parts import Failure, Note, TextPart
from server.data.tables import Frame

FIXTURES = pathlib.Path(__file__).parent / "data_fixtures"
MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
RELATIONS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
WORD = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
STYLES = {"general": 0, "date": 1, "percent": 2, "usd": 3, "euro": 4, "stamp": 5}


def package(files: dict[str, str]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return buffer.getvalue()


def workbook(sheets: dict[str, list[list]], date1904: bool = False) -> bytes:
    """A workbook laid out as Excel writes one. A cell is a value or (style, number)."""
    strings: list[str] = []
    files = {}

    def cell(reference, value):
        if value is None:
            return ""
        if isinstance(value, tuple):
            style, number = value
            return f'<c r="{reference}" s="{STYLES[style]}"><v>{number}</v></c>'
        if isinstance(value, bool):
            return f'<c r="{reference}" t="b"><v>{int(value)}</v></c>'
        if isinstance(value, str):
            strings.append(value)
            return f'<c r="{reference}" t="s"><v>{len(strings) - 1}</v></c>'
        return f'<c r="{reference}"><v>{value}</v></c>'

    entries, relations = [], []
    for number, (name, rows) in enumerate(sheets.items(), start=1):
        body = "".join(
            f'<row r="{r}">' + "".join(cell(f"{'ABCDEFGH'[c]}{r}", v) for c, v in enumerate(row)) + "</row>"
            for r, row in enumerate(rows, start=1)
        )
        files[f"xl/worksheets/sheet{number}.xml"] = f'<worksheet xmlns="{MAIN}"><sheetData>{body}</sheetData></worksheet>'
        entries.append(f'<sheet name="{name}" sheetId="{number}" r:id="rId{number}"/>')
        relations.append(f'<Relationship Id="rId{number}" Target="worksheets/sheet{number}.xml"/>')
    files["xl/workbook.xml"] = (
        f'<workbook xmlns="{MAIN}" xmlns:r="{RELATIONS}"><workbookPr date1904="{int(date1904)}"/>'
        f'<sheets>{"".join(entries)}</sheets></workbook>'
    )
    files["xl/_rels/workbook.xml.rels"] = (
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        f'{"".join(relations)}</Relationships>'
    )
    files["xl/sharedStrings.xml"] = (
        f'<sst xmlns="{MAIN}">' + "".join(f"<si><t>{escape(s)}</t></si>" for s in strings) + "</sst>"
    )
    files["xl/styles.xml"] = (
        f'<styleSheet xmlns="{MAIN}"><numFmts>'
        '<numFmt numFmtId="164" formatCode="&quot;$&quot;#,##0.00;[Red]-&quot;$&quot;#,##0.00"/>'
        '<numFmt numFmtId="165" formatCode="[$€-407]#,##0"/>'
        '<numFmt numFmtId="166" formatCode="yyyy-mm-dd\\ hh:mm"/></numFmts>'
        '<cellStyleXfs><xf numFmtId="14"/></cellStyleXfs>'
        '<cellXfs><xf numFmtId="0"/><xf numFmtId="14"/><xf numFmtId="10"/><xf numFmtId="164"/>'
        '<xf numFmtId="165"/><xf numFmtId="166"/></cellXfs></styleSheet>'
    )
    return package(files)


def paragraph(text: str, style: str = "") -> str:
    properties = f'<w:pPr><w:pStyle w:val="{style}"/></w:pPr>' if style else ""
    return f"<w:p>{properties}<w:r><w:t>{escape(text)}</w:t></w:r></w:p>"


def document(body: str) -> bytes:
    return package({"word/document.xml": f'<w:document xmlns:w="{WORD}"><w:body>{body}</w:body></w:document>'})


def upload(data: ChatData, content: bytes, filename: str):
    """A file as their protocol sends one that a widget returns: base64 with its type."""
    item = {"content": base64.b64encode(content).decode(),
            "data_format": {"data_type": extension_of(filename), "filename": filename}}
    return data.ingest({"items": [item]}, {"kind": "file", "name": filename, "input_args": {}})


class Delimited(unittest.TestCase):
    def table(self, content: bytes, extension="csv") -> Frame:
        (frame,) = read_file(content, extension)
        return frame

    def test_commas_tabs_semicolons_and_pipes(self):
        for delimiter in (",", "\t", ";", "|"):
            with self.subTest(delimiter=delimiter):
                text = delimiter.join(["name", "qty"]) + "\n" + delimiter.join(["a", "1"]) + "\n"
                self.assertEqual(self.table(text.encode()).rows, [["a", 1]])

    def test_quoted_delimiters_and_line_breaks(self):
        frame = self.table(b'name,note,qty\n"Smith, J.","two\nlines",2\n')
        self.assertEqual(frame.rows, [["Smith, J.", "two\nlines", 2]])

    def test_encodings(self):
        for data in ("name,qty\nMüller,1\n".encode("utf-8-sig"), "name,qty\nMüller,1\n".encode("utf-16"),
                     "name,qty\nMüller,1\n".encode("cp1252")):
            self.assertEqual(self.table(data).rows, [["Müller", 1]])

    def test_no_header_line_and_a_title_above_the_header(self):
        frame = self.table(b"1,2\n3,4\n")
        self.assertEqual([c.name for c in frame.columns], ["column_1", "column_2"])
        frame = self.table(b"Desk report,,\nname,qty,px\na,1,2\n")
        self.assertEqual((frame.name, [c.name for c in frame.columns]), ("Desk report", ["name", "qty", "px"]))

    def test_decimal_commas_only_in_semicolon_files(self):
        self.assertEqual(csv_frame("a;b\nx;1.234,50\ny;about 5").rows[0][1], "1.234,50")  # not all alike
        self.assertEqual(csv_frame("a;b\nx;1.234,50\ny;7").rows, [["x", 1234.5], ["y", 7.0]])
        self.assertEqual(csv_frame('a,b\nx,"48,20"\ny,"1,5"').rows, [["x", "48,20"], ["y", "1,5"]])


class Workbooks(unittest.TestCase):
    def test_sheets_strings_dates_percent_and_money(self):
        content = workbook({
            "Positions": [
                ["Ticker", "As of", "Weight", "Value", "Cost", "Open", "Count"],
                ["ABC & Co", ("date", 46385), ("percent", 0.315), ("usd", 1200.5), ("euro", 900), True, 3],
                ["XY", ("date", 46386), ("percent", 0.08), ("usd", -5), ("euro", 4), False, 4],
            ],
            "Times": [["When"], [("stamp", 46385.5)]],
            "Empty": [],
        })
        positions, times = read_file(content, "xlsx")
        self.assertEqual(positions.name, "Positions")
        self.assertEqual([c.name for c in positions.columns],
                         ["ticker", "as_of", "weight", "value", "cost", "open", "count"])
        self.assertEqual([(c.type, c.unit) for c in positions.columns],
                         [("text", None), ("date", None), ("number", "%"), ("number", "$"), ("number", "€"),
                          ("boolean", None), ("integer", None)])
        self.assertEqual(positions.rows[0], ["ABC & Co", "2026-12-29", 31.5, 1200.5, 900.0, 1, 3])
        self.assertEqual(times.rows, [["2026-12-29T12:00:00"]])

    def test_the_1904_date_system_gaps_and_a_title_row(self):
        content = workbook({"Data": [["Quarterly book"], ["a", "b", "c"], [("date", 44923), None, "x"]]}, date1904=True)
        (frame,) = read_file(content, "xlsx")
        self.assertEqual(frame.name, "Data (Quarterly book)")
        self.assertEqual(frame.rows, [["2026-12-29", None, "x"]])

    def test_as_a_widget_file_it_becomes_queryable(self):
        data = ChatData("chat")
        cards = upload(data, workbook({"A": [["k", "v"], ["x", 1]], "B": [["k", "w"], ["x", 2]]}), "book.xlsx")
        self.assertEqual([(c.table, c.name) for c in cards], [("t1", "book.xlsx: A"), ("t1_2", "book.xlsx: B")])
        self.assertEqual(data.query("SELECT v + w FROM t1 JOIN t1_2 USING (k)").rows, [[3]])
        self.assertEqual(data.sources["S1"]["rows"], 2)


class Attached(unittest.TestCase):
    def test_bytes_of_an_attached_file(self):
        data = ChatData("chat")
        (card,) = data.ingest_file((FIXTURES / "holdings.csv").read_bytes(), "holdings.csv")
        self.assertEqual((card.table, card.name, card.rows), ("t1", "holdings.csv", 5))
        (card,) = data.ingest_file(document(paragraph("The mandate ends in June.")), "letter.docx")
        self.assertEqual(data.search("mandate")[0].sid, "S2")
        self.assertEqual([data.sources[s]["kind"] for s in ("S1", "S2")], ["file", "file"])
        data.ingest_file(b"a,b\n1,2\n", "holdings.csv")  # the same name again replaces it
        self.assertEqual(data.query("SELECT a, b FROM t1").rows, [[1, 2]])
        (card,) = data.ingest_file(b"broken", "x.xlsx")
        self.assertEqual((card.kind, len(data.sources)), ("error", 2))


class Documents(unittest.TestCase):
    def test_headings_paragraphs_and_tables(self):
        cell = lambda text: f"<w:tc>{paragraph(text)}</w:tc>"
        table = "".join(f"<w:tr>{cell(a)}{cell(b)}</w:tr>" for a, b in (("Desk", "Limit"), ("FX", "1,000,000")))
        content = document(
            paragraph("Risk policy", "Heading1") + paragraph("Limits are reviewed yearly.")
            + paragraph("Desk limits", "Heading2") + f"<w:tbl>{table}</w:tbl>"
        )
        frame, text = read_file(content, "docx")
        self.assertEqual((frame.name, frame.rows), ("Desk limits", [["FX", 1000000]]))
        self.assertEqual(text.text, "# Risk policy\n\nLimits are reviewed yearly.\n\n## Desk limits\n\n[table]")

    def test_text_markdown_html_and_json(self):
        (text,) = read_file(b"Just a line.", "txt")
        self.assertIsInstance(text, TextPart)
        frame, _ = read_file(b"# T\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\nAfter.", "md")
        self.assertEqual((frame.name, frame.rows), ("T", [[1, 2]]))
        page = (FIXTURES / "html_table_widget.html").read_bytes()
        (frame,) = read_file(page, "html")
        self.assertEqual(len(frame.rows), 5)
        (frame,) = read_file(b'[{"a": 1}]', "json")
        self.assertEqual(frame.rows, [[1]])


class Pdf(unittest.TestCase):
    CONTENT = b"%PDF-1.4 not really"

    @staticmethod
    def risk_note() -> bytes:
        """The weekly risk note of the sample fund, as the demo's backend serves it."""
        demo = pathlib.Path(__file__).resolve().parents[2] / "demo"
        if str(demo) not in sys.path:
            sys.path.insert(0, str(demo))
        from pack import Pack
        from sources.research import risk_report

        return risk_report(Pack(demo / "packs" / "invented"), {})

    def test_the_reader_that_ships_reads_the_samples_risk_note(self):
        """The image has no `pypdf`: this is the one under server/vendor."""
        reader = files.pdf_reader()
        self.assertEqual(pathlib.Path(reader.__file__).parent, files.VENDOR / "pypdf")
        data = ChatData("chat")
        (card,) = upload(data, self.risk_note(), "risk-note.pdf")
        self.assertEqual(card.kind, "text")
        [found, *_] = data.search("one-day value at risk")
        self.assertIn("1.36%", found.text)
        self.assertEqual(data.ledger.check("One-day value at risk is 1.36% of the fund [S1]."), [])

    def test_a_reader_of_the_image_comes_first(self):
        with self.fake("Theirs."):
            self.assertEqual(read_file(self.CONTENT, "pdf")[0].text, "Theirs.")

    def test_what_is_no_pdf_and_what_is_locked_is_said_so(self):
        for damaged in (self.CONTENT, b"", b"GIF89a", self.risk_note()[:400]):
            with self.subTest(damaged=damaged[:20]):
                (note,) = read_file(damaged, "pdf")
                self.assertIsInstance(note, Note)
                self.assertIn("cannot be read", note.message)
        for password, message in (("secret", "a PDF with a password"), ("", None)):
            writer = files.pdf_reader().PdfWriter(clone_from=io.BytesIO(self.risk_note()))
            writer.encrypt(password, owner_password="owner", algorithm="AES-256")
            locked = io.BytesIO()
            writer.write(locked)
            (part,) = read_file(locked.getvalue(), "pdf")
            with self.subTest(password=password):  # locked against changes only: it opens
                self.assertIn(message or "1.36%", part.message if message else part.text)

    def test_without_the_reader_it_is_listed_and_said_so(self):
        with mock.patch.dict(sys.modules, {"pypdf": None}):
            self.assertIsNone(files.pdf_reader())
            (note,) = read_file(self.CONTENT, "pdf")
        self.assertIsInstance(note, Note)
        self.assertIn("cannot be read here", note.message)

    def fake(self, *pages):
        module = types.ModuleType("pypdf")

        class Reader:
            is_encrypted = False

            def __init__(self, stream):
                self.pages = [types.SimpleNamespace(extract_text=lambda text=text: text) for text in pages]

        module.PdfReader = Reader
        return mock.patch.dict(sys.modules, {"pypdf": module})

    def test_with_the_reader_passages_know_their_page(self):
        data = ChatData("chat")
        with self.fake("Introduction.", "", "The capital ratio was 14.2% at year end."):
            (card,) = upload(data, self.CONTENT, "annual.pdf")
        self.assertEqual((card.kind, card.pages), ("text", 2))
        self.assertIn("2 pages", card.text)
        found = data.search("capital ratio")[0]
        self.assertEqual((found.page, found.name), (3, "annual.pdf"))
        self.assertEqual(data.ledger.check("The capital ratio was 14.2% [S1]."), [])

    def test_the_setting_switches_it_off(self):
        with mock.patch.dict("os.environ", {"PDF_TEXT": "off"}):
            (note,) = read_file(self.risk_note(), "pdf")
        self.assertIn("switched off", note.message)
        with self.fake("Read."), mock.patch.dict("os.environ", {"PDF_TEXT": "auto"}):
            (part,) = read_file(self.CONTENT, "pdf")
        self.assertEqual(part.text, "Read.")

    def test_pages_past_the_limit_are_said_to_be_unread(self):
        with self.fake(*["Page."] * 1003):
            text, note = read_file(self.CONTENT, "pdf")
        self.assertEqual((len(text.pages), note.message), (1000, "the last 3 pages of this PDF were not read"))

    def test_a_scan_has_no_text(self):
        with self.fake("", "  "):
            (note,) = read_file(self.CONTENT, "pdf")
        self.assertIn("scan", note.message)


class Unreadable(unittest.TestCase):
    def test_broken_files_fail_softly(self):
        for extension in ("xlsx", "docx"):
            (failure,) = read_file(b"not a zip at all", extension)
            self.assertIsInstance(failure, Failure)
            self.assertEqual(failure.error_type, "unreadable_file")
        (failure,) = read_file(package({"other.xml": "<a/>"}), "docx")
        self.assertEqual(failure.error_type, "unreadable_file")

    def test_a_file_that_unpacks_too_large_is_refused(self):
        with mock.patch("server.data.files.MAX_UNZIPPED_BYTES", 1000):
            (failure,) = read_file(document(paragraph("x" * 5000)), "docx")
        self.assertIn("unpacks to more than", failure.message)

    def test_too_large_binary_and_image(self):
        (failure,) = read_file(b"a" * (MAX_FILE_BYTES + 1), "txt")
        self.assertEqual(failure.error_type, "too_large")
        for content, extension in ((b"\x00\x01\x02", "bin"), (b"\x89PNG", "png")):
            (note,) = read_file(content, extension)
            self.assertIsInstance(note, Note)

    def test_a_garbled_base64_file(self):
        data = ChatData("chat")
        entry = {"items": [{"content": "", "data_format": {"data_type": "xlsx", "filename": "e.xlsx"}}]}
        (card,) = data.ingest(entry, {"kind": "file", "name": "e.xlsx"})
        self.assertEqual(card.kind, "error")
        self.assertIn("e.xlsx arrived empty or garbled", card.text)

    def test_extensions(self):
        self.assertEqual(extension_of("A.B.XLSX"), "xlsx")
        self.assertEqual(extension_of(None, "https://h/x/report.pdf?sig=a.b#p"), "pdf")
        self.assertEqual(extension_of("noext", "https://h.example/path"), "")


if __name__ == "__main__":
    unittest.main()
