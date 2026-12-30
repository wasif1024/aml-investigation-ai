"""A minimal, dependency-free text PDF writer for SAR draft exports (HIT-04).

Plain text only: Helvetica, US Letter, wrapped lines, as many pages as needed. Characters
outside Latin-1 are replaced, so the output is always a valid PDF 1.4 file.
"""

import textwrap

_PAGE_WIDTH = 612
_PAGE_HEIGHT = 792
_MARGIN = 54
_FONT_SIZE = 10
_LEADING = 14
_WRAP_COLUMNS = 95
_LINES_PER_PAGE = (_PAGE_HEIGHT - 2 * _MARGIN) // _LEADING


def _escape(line: str) -> str:
    safe = line.encode("latin-1", errors="replace").decode("latin-1")
    return safe.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _wrap(lines: list[str]) -> list[str]:
    wrapped: list[str] = []
    for line in lines:
        if not line.strip():
            wrapped.append("")
            continue
        indent = " " * (len(line) - len(line.lstrip()))
        wrapped.extend(
            textwrap.wrap(
                line,
                width=_WRAP_COLUMNS,
                subsequent_indent=indent,
                break_long_words=True,
                break_on_hyphens=False,
            )
        )
    return wrapped


def render_text_pdf(lines: list[str]) -> bytes:
    """Return a PDF document showing ``lines`` in order."""
    wrapped = _wrap(lines) or [""]
    pages = [
        wrapped[start : start + _LINES_PER_PAGE]
        for start in range(0, len(wrapped), _LINES_PER_PAGE)
    ]

    # Objects: 1 catalog, 2 page tree, 3 font, then a page and its content stream per page.
    objects: list[bytes] = []
    page_ids = [4 + 2 * index for index in range(len(pages))]
    objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    kids = " ".join(f"{page_id} 0 R" for page_id in page_ids)
    objects.append(f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>".encode())
    objects.append(
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"
    )
    for page_id, page_lines in zip(page_ids, pages, strict=True):
        commands = [
            "BT",
            f"/F1 {_FONT_SIZE} Tf",
            f"{_LEADING} TL",
            f"{_MARGIN} {_PAGE_HEIGHT - _MARGIN} Td",
        ]
        commands.extend(f"({_escape(line)}) Tj T*" for line in page_lines)
        commands.append("ET")
        stream = "\n".join(commands).encode("latin-1")
        objects.append(
            (
                f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {_PAGE_WIDTH} {_PAGE_HEIGHT}] "
                f"/Resources << /Font << /F1 3 0 R >> >> /Contents {page_id + 1} 0 R >>"
            ).encode()
        )
        objects.append(
            b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream"
        )

    output = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets: list[int] = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(output))
        output += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    xref_offset = len(output)
    output += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    output += b"".join(f"{offset:010d} 00000 n \n".encode() for offset in offsets)
    output += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_offset}\n%%EOF\n"
    ).encode()
    return bytes(output)
