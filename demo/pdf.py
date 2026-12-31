"""A very small PDF writer: headings, lines of text and tables, on as many small pages as they need.

It uses the two fonts every PDF reader has, so nothing is embedded and nothing is installed.
"""

from __future__ import annotations

# Workspace shows a page at its own size, one pixel to the point. This one is whole in half a dashboard
# beside the docked chat, some 390 px, where an A4 page would lose its right third.
PAGE_WIDTH, PAGE_HEIGHT, MARGIN = 384, 640, 26
ACROSS = PAGE_WIDTH - 2 * MARGIN
REGULAR, BOLD = "F1", "F2"


# The widths of the two fonts' letters from the space to "~", in thousandths of the size (Adobe's metrics).
_WIDTHS = {
    REGULAR: """278 278 355 556 556 889 667 191 333 333 389 584 278 333 278 278
        556 556 556 556 556 556 556 556 556 556 278 278 584 584 584 556
        1015 667 667 722 722 667 611 778 722 278 500 667 556 833 722 778
        667 778 722 667 611 722 667 944 667 667 611 278 278 278 469 556
        333 556 556 500 556 556 278 556 556 222 222 500 222 833 556 556
        556 556 333 500 278 556 500 722 500 500 500 334 260 334 584""",
    BOLD: """278 333 474 556 556 889 722 238 333 333 389 584 278 333 278 278
        556 556 556 556 556 556 556 556 556 556 333 333 584 584 584 611
        975 722 722 722 722 667 611 778 722 278 556 722 611 833 722 778
        667 778 722 667 611 722 667 944 667 667 611 333 278 333 584 556
        333 556 611 556 611 556 333 611 611 278 278 556 278 889 611 611
        611 611 389 556 333 611 556 778 556 556 500 389 280 389 584""",
}
_WIDTH_OF = {font: [int(w) for w in widths.split()] for font, widths in _WIDTHS.items()}


def _width(text: str, font: str, size: float) -> float:
    widths = _WIDTH_OF[font]
    return sum(widths[ord(ch) - 32] if 32 <= ord(ch) < 127 else 556 for ch in text) * size / 1000


def _escape(text: str) -> bytes:
    raw = text.encode("cp1252", "replace")
    return raw.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")


class Document:
    def __init__(self, title: str) -> None:
        self.title = title
        self.pages: list[list[bytes]] = [[]]
        self.y = PAGE_HEIGHT - MARGIN

    def _room(self, height: float) -> None:
        if self.y - height < MARGIN:
            self.pages.append([])
            self.y = PAGE_HEIGHT - MARGIN

    def _put(self, x: float, text: str, font: str, size: float) -> None:
        self.pages[-1].append(
            f"BT /{font} {size} Tf {x:.1f} {self.y:.1f} Td (".encode() + _escape(text) + b") Tj ET"
        )

    def line(self, text: str, *, size: float = 9, bold: bool = False, gap: float = 4) -> None:
        """A paragraph: as many lines as the text needs."""
        font = BOLD if bold else REGULAR
        lines = [""]
        for word in text.split():
            longer = f"{lines[-1]} {word}".lstrip()
            if _width(longer, font, size) > ACROSS and lines[-1]:
                lines.append(word)
            else:
                lines[-1] = longer
        for part in lines:
            self._room(size + gap)
            self.y -= size
            self._put(MARGIN, part, font, size)
            self.y -= gap

    def space(self, height: float = 10) -> None:
        self.y -= height

    def table(self, header: list[str], rows: list[list[str]], *, right: tuple[int, ...] = (), size: float = 8.5) -> None:
        """Each column is as wide as its longest cell, and the room left over stands between them.
        The columns in `right` hold figures and are set flush right."""
        widths = [
            max(_width(head, BOLD, size), *(_width(row[at], REGULAR, size) for row in rows)) for at, head in enumerate(header)
        ]
        between = (ACROSS - sum(widths)) / (len(widths) - 1)
        gap = 6

        def draw(cells: list[str], font: str) -> None:
            self.y -= size
            left = MARGIN
            for at, (cell, width) in enumerate(zip(cells, widths)):
                self._put(left + width - _width(cell, font, size) if at in right else left, cell, font, size)
                left += width + between
            self.y -= gap

        self._room(3 * (size + gap))
        draw(header, BOLD)
        for row in rows:
            if self.y - (size + gap) < MARGIN:
                self._room(size + gap + 1)
                draw(header, BOLD)
            draw(row, REGULAR)

    def bytes(self) -> bytes:
        fonts = 3  # objects 3 and 4 are the fonts; 1 is the catalog, 2 the page tree
        objects: list[bytes] = [
            b"<< /Type /Catalog /Pages 2 0 R >>",
            b"",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>",
        ]
        kids = []
        for number, page in enumerate(self.pages, 1):
            footer = f"BT /{REGULAR} 7.5 Tf {MARGIN} 14 Td (".encode() + _escape(
                f"{self.title} · page {number} of {len(self.pages)}"
            ) + b") Tj ET"
            stream = b"\n".join([*page, footer])
            page_id = len(objects) + 1
            kids.append(f"{page_id} 0 R")
            objects.append(
                f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {PAGE_WIDTH} {PAGE_HEIGHT}] "
                f"/Resources << /Font << /{REGULAR} {fonts} 0 R /{BOLD} {fonts + 1} 0 R >> >> "
                f"/Contents {page_id + 1} 0 R >>".encode()
            )
            objects.append(b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream))
        objects[1] = f"<< /Type /Pages /Count {len(kids)} /Kids [{' '.join(kids)}] >>".encode()

        out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        offsets = []
        for number, body in enumerate(objects, 1):
            offsets.append(len(out))
            out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
        table_at = len(out)
        out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
        out += b"".join(f"{offset:010d} 00000 n \n".encode() for offset in offsets)
        out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{table_at}\n%%EOF\n".encode()
        return bytes(out)
