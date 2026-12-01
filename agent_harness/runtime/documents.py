"""Read bounded, workspace-local document snapshots with reproducible source locations."""
import codecs
import csv
from datetime import datetime, timedelta
import io
import json
from pathlib import Path
import posixpath
import re
import subprocess
import sys
import tempfile
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree as ET
import zipfile
import zlib

from ..errors import HarnessError
from .paths import digest, inside
from .processes import child_environment


SUPPORTED_EXTENSIONS = frozenset({".csv", ".docx", ".md", ".pdf", ".txt", ".xlsx"})
MAX_DOCUMENT_BYTES = 16 * 1024 * 1024
MAX_XML_BYTES = 16 * 1024 * 1024
MAX_PACKAGE_BYTES = 64 * 1024 * 1024
MAX_PACKAGE_PARTS = 4096
MAX_XML_ELEMENTS = 400_000
MAX_TEXT_CHARS = 4_000_000
MAX_ITEMS = 20_000
MAX_ITEM_CHARS = 2000
MAX_READ_ITEMS = 60
MAX_READ_CHARS = 24_000
MAX_SOURCE_ROWS = 100_000
MAX_PDF_PAGES = 300
PDF_TIMEOUT_SECONDS = 20


def _limit(message):
    return HarnessError("document_limit", message + " Split the document and try again.", "tool")


def _invalid(message):
    return HarnessError("invalid_document", message, "tool")


class _BoundedTree(ET.TreeBuilder):
    def __init__(self, package):
        super().__init__()
        self.package = package
        self.depth = 0

    def start(self, tag, attrs):
        self.depth += 1
        self.package.elements += 1
        if self.depth > 96 or self.package.elements > MAX_XML_ELEMENTS:
            raise _limit("The Office XML exceeds the nesting or element limit.")
        return super().start(tag, attrs)

    def end(self, tag):
        self.depth -= 1
        return super().end(tag)

    def doctype(self, name, pubid, system):
        raise _invalid("Office document XML must not declare a DTD or entities.")


class _OfficeParts:
    def __init__(self, archive):
        self.archive = archive
        self.elements = 0
        self.bytes_read = 0
        entries = archive.infolist()
        if len(entries) > MAX_PACKAGE_PARTS or sum(p.file_size for p in entries) > MAX_PACKAGE_BYTES:
            raise _limit("The expanded Office package exceeds the part count or 64 MiB limit.")
        self.names = set(archive.namelist())
        if len(self.names) != len(entries):
            raise _invalid("The Office package contains duplicate part names.")

    def xml(self, name):
        if name not in self.names:
            raise _invalid("A required Office XML part is missing. Save a fresh copy and try again.")
        info = self.archive.getinfo(name)
        self.bytes_read += info.file_size
        if info.file_size > MAX_XML_BYTES or self.bytes_read > MAX_PACKAGE_BYTES:
            raise _limit("Office XML exceeds the 16 MiB part or 64 MiB total reading limit.")
        if info.flag_bits & 1:
            raise HarnessError("document_encrypted", "Save a password-free Office copy and try again.", "tool")
        if info.compress_type not in {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED}:
            raise _invalid("This Office XML part uses unsupported compression. Export a fresh copy.")
        with self.archive.open(info) as member:
            xml = member.read(MAX_XML_BYTES + 1)
        if len(xml) > MAX_XML_BYTES:
            raise _limit("An Office XML part exceeds 16 MiB.")
        return ET.fromstring(xml, parser=ET.XMLParser(target=_BoundedTree(self)))

    def relationships(self, part):
        folder, basename = posixpath.split(part)
        name = posixpath.join(folder, "_rels", basename + ".rels")
        if name not in self.names:
            return {}
        return {rel.attrib["Id"]: rel for rel in self.xml(name).findall("{*}Relationship")}


def _target(part, rel):
    target = urlsplit(unquote(rel.attrib["Target"]))
    if (rel.get("TargetMode", "").lower() == "external" or target.scheme or target.netloc
            or not target.path or "\\" in target.path):
        raise _invalid("This Office document points to an external or invalid part. Save a self-contained copy.")
    name = posixpath.normpath(posixpath.join(posixpath.dirname(part), target.path)).lstrip("/")
    if name == ".." or name.startswith("../"):
        raise _invalid("An Office relationship points outside the document package.")
    return name


def _part_by_type(relationships, part, kind, default):
    for rel in relationships.values():
        if rel.get("Type", "").rsplit("/", 1)[-1] == kind:
            return _target(part, rel)
    return default


def _word_blocks(container, namespace, wanted):
    wrappers = {namespace + tag for tag in ("sdt", "sdtContent", "customXml", "ins", "moveTo")}
    for child in container:
        if child.tag in wanted:
            yield child
        elif child.tag in wrappers:
            yield from _word_blocks(child, namespace, wanted)


def _word_text(node, ns):
    parts = []
    hidden = {ns + tag for tag in ("pPr", "rPr", "tblPr", "trPr", "tcPr", "del", "moveFrom")}
    stack = [node]
    while stack:
        element = stack.pop()
        if element.tag in hidden:
            continue
        if element.tag == ns + "t":
            parts.append(element.text or "")
        elif element.tag == ns + "tab":
            parts.append("\t")
        elif element.tag in (ns + "br", ns + "cr") or (element.tag == ns + "p" and parts):
            parts.append("\n")
        stack.extend(reversed(element))
    return "".join(parts)


def _word(parts):
    main = _part_by_type(parts.relationships(""), "", "officeDocument", "word/document.xml")
    document = parts.xml(main)
    body = document.find("{*}body")
    if body is None:
        raise _invalid("The Word document has no document body.")
    ns = body.tag.removesuffix("body")
    paragraph = table = 0
    for block in _word_blocks(body, ns, {ns + "p", ns + "tbl"}):
        if block.tag == ns + "p":
            paragraph += 1
            yield f"paragraph {paragraph}", _word_text(block, ns)
        else:
            table += 1
            for row, tr in enumerate(_word_blocks(block, ns, {ns + "tr"}), 1):
                cells = [_word_text(tc, ns) for tc in _word_blocks(tr, ns, {ns + "tc"})]
                if any(cell.strip() for cell in cells):
                    yield f"table {table} row {row}", " | ".join(cells)


def _column(number):
    letters = ""
    while number:
        number, remainder = divmod(number - 1, 26)
        letters = chr(65 + remainder) + letters
    return letters


def _row_text(cells):
    parts = []
    length = 0
    for reference, value in cells:
        if value:
            length += len(value) + len(reference) + 5
            if length > MAX_TEXT_CHARS:
                raise _limit("One row exceeds the extracted text limit.")
            parts.append(f"{reference}: {value}")
    return " | ".join(parts)


def _decode(data):
    if data.startswith((codecs.BOM_UTF32_LE, codecs.BOM_UTF32_BE)):
        encoding = "utf-32"
    elif data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        encoding = "utf-16"
    else:
        encoding = "utf-8-sig"
    try:
        text = data.decode(encoding)
    except UnicodeError:
        text = None
    if text is None or "\x00" in text:
        raise HarnessError("document_encoding", "Save this text as UTF-8 or Unicode with a byte-order mark.", "tool")
    return text


def _text_lines(text):
    for line, value in enumerate(io.StringIO(text, newline=None), 1):
        if line > MAX_SOURCE_ROWS:
            raise _limit("The text exceeds the 100,000 line limit.")
        yield f"line {line}", value.rstrip("\n")


def _csv_rows(text):
    stream = io.StringIO(text, newline="")
    prefix = re.match(r"(?i)sep=([,;|\t])(?:\r\n|\r|\n)", text)
    if prefix:
        delimiter = prefix[1]
        stream.seek(prefix.end())
    else:
        sample = text[:8192]
        try:
            delimiter = csv.Sniffer().sniff(sample, delimiters=",;\t|").delimiter
        except csv.Error:
            # Uneven rows are valid. Use the first record when the sample is inconclusive.
            delimiters = ",;\t|"
            delimiter = max(delimiters, key=lambda d: len(next(
                csv.reader(io.StringIO(sample, newline=""), delimiter=d), [])))
    try:
        for index, row in enumerate(csv.reader(stream, delimiter=delimiter, strict=True), 1):
            if index > MAX_SOURCE_ROWS or len(row) > 16_384:
                raise _limit("CSV exceeds 100,000 records or 16,384 columns.")
            yield f"row {index}", _row_text((_column(col), value) for col, value in enumerate(row, 1))
    except csv.Error as exc:
        if "field larger" in str(exc):
            raise _limit("A CSV field exceeds the parser's field size limit.") from exc
        raise _invalid("CSV quoting is invalid. Export a fresh CSV and try again.") from exc


def _rich_string(node):
    if node is None:
        return ""
    # Phonetic guides have their own text nodes and must not be included twice.
    return "".join(t.text or "" for t in node.findall("{*}t") + node.findall("{*}r/{*}t"))


def _date_format(number, code):
    if number == 46:
        return "duration"
    if number in {18, 19, 20, 21, 32, 33, 45, 47, 55, 56}:
        return "time"
    if 14 <= number <= 22 or 27 <= number <= 36 or 50 <= number <= 58:
        return "date"
    if not code:
        return ""
    code = re.sub(r'"[^"]*"|\\.|_.|\*.', "", code.split(";", 1)[0].lower())
    if re.search(r"\[(?:h+|m+|s+)\]", code):
        return "duration"
    code = re.sub(r"\[[^\]]*\]", "", code)
    if "y" in code or "d" in code:
        return "date"
    if "h" in code or "s" in code:
        return "time"
    return "date" if "m" in code else ""


def _date_styles(root):
    custom = {int(fmt.attrib["numFmtId"]): fmt.get("formatCode", "") for fmt in root.findall("{*}numFmts/{*}numFmt")}
    result = []
    for style in root.findall("{*}cellXfs/{*}xf"):
        number = int(style.get("numFmtId", 0))
        result.append(_date_format(number, custom.get(number, "")))
    return result


def _excel_date(value, kind, use_1904):
    try:
        serial = float(value)
        if kind == "duration":
            return str(timedelta(milliseconds=round(serial * 86_400_000)))
        days, fraction = divmod(serial, 1)
        base = datetime(1904, 1, 1) if use_1904 else datetime(1899, 12, 30)
        offset = int(not use_1904 and 0 < days < 60)
        dt = base + timedelta(days=days + offset, milliseconds=round(fraction * 86_400_000))
        clock = dt.time().isoformat(timespec="milliseconds" if dt.microsecond else "seconds")
        if kind == "time":
            return clock
        # Excel's 1900-date system also represents the fictitious leap day.
        day = "1900-02-29" if not use_1904 and days == 60 else dt.date().isoformat()
        return day + "T" + clock if fraction else day
    except (OverflowError, ValueError):
        return value


def _cell_text(cell, strings, styles, use_1904):
    kind = cell.get("t", "n")
    value = cell.findtext("{*}v", default="")
    if kind == "inlineStr":
        value = _rich_string(cell.find("{*}is"))
    elif kind == "s" and value:
        index = int(value)
        if not 0 <= index < len(strings):
            raise _invalid("A cell references a missing shared string.")
        value = strings[index]
    elif kind == "b" and value:
        value = {"0": "FALSE", "1": "TRUE", "false": "FALSE", "true": "TRUE"}[value]
    elif kind == "n" and value and styles:
        index = int(cell.get("s", 0))
        if not 0 <= index < len(styles):
            raise _invalid("A cell references a missing number format.")
        if styles[index]:
            value = _excel_date(value, styles[index], use_1904)
    formula = cell.find("{*}f")
    if formula is not None and formula.text:
        expression = "=" + formula.text
        return f"{expression} (cached: {value})" if value else expression
    if formula is not None and not value:
        return "[formula without a stored expression or cached value]"
    return value


_CELL_REFERENCE = re.compile(r"([A-Z]{1,3})([1-9][0-9]{0,6})")


def _sheet_rows(sheet, name, strings, styles, use_1904):
    previous = 0
    seen = set()
    for row in sheet.findall("{*}sheetData/{*}row"):
        cells = row.findall("{*}c")
        first = _CELL_REFERENCE.fullmatch(cells[0].get("r", "")) if cells else None
        number = int(row.get("r", first[2] if first else previous + 1))
        previous = number
        if number in seen or not 1 <= number <= 1_048_576:
            raise _invalid("A worksheet contains a duplicate or invalid row coordinate.")
        seen.add(number)
        column = 0
        row_chars = 0
        values = {}
        for cell in cells:
            ref = cell.get("r")
            if ref is None:
                column += 1
                ref = _column(column) + str(number)
            else:
                match = _CELL_REFERENCE.fullmatch(ref)
                if not match or int(match[2]) != number:
                    raise _invalid("A worksheet contains an invalid cell coordinate.")
                column = 0
                for char in match[1]:
                    column = column * 26 + ord(char) - 64
            if column > 16_384 or column in values:
                raise _invalid("A worksheet contains an invalid or duplicate cell column.")
            value = _cell_text(cell, strings, styles, use_1904)
            row_chars += len(value)
            if row_chars > MAX_TEXT_CHARS:
                raise _limit("One worksheet row exceeds the extracted text limit.")
            values[column] = (ref, value)
        populated = [values[col] for col in sorted(values) if values[col][1]]
        if populated:
            first_ref, last_ref = populated[0][0], populated[-1][0]
            span = first_ref if first_ref == last_ref else f"{first_ref}:{last_ref}"
            yield f"'{name}'!{span}", _row_text(populated)


def _excel(parts):
    main = _part_by_type(parts.relationships(""), "", "officeDocument", "xl/workbook.xml")
    book = parts.xml(main)
    relationships = parts.relationships(main)
    folder = posixpath.dirname(main)
    shared = _part_by_type(relationships, main, "sharedStrings", posixpath.join(folder, "sharedStrings.xml"))
    styles_name = _part_by_type(relationships, main, "styles", posixpath.join(folder, "styles.xml"))
    strings = [_rich_string(node) for node in parts.xml(shared).findall("{*}si")] if shared in parts.names else []
    styles = _date_styles(parts.xml(styles_name)) if styles_name in parts.names else []
    props = book.find("{*}workbookPr")
    use_1904 = props is not None and props.get("date1904", "").lower() in {"1", "true"}
    seen = set()
    sheets = book.find("{*}sheets")
    if sheets is None:
        raise _invalid("The workbook has no sheet list.")
    for sheet in sheets.findall("{*}sheet"):
        name = sheet.attrib["name"]
        if not 1 <= len(name) <= 31 or name.casefold() in seen:
            raise _invalid("Worksheet names must be valid and unique.")
        seen.add(name.casefold())
        rel_id = next((value for key, value in sheet.attrib.items() if key.endswith("}id")), None)
        rel = relationships.get(rel_id)
        if rel is None:
            raise _invalid("A worksheet relationship is missing.")
        if rel.get("Type", "").rsplit("/", 1)[-1] == "worksheet":
            sheet_data = parts.xml(_target(main, rel))
            yield from _sheet_rows(sheet_data, name.replace("'", "''"), strings, styles, use_1904)


def _pdf(data, warnings):
    worker = Path(__file__).resolve().with_name("pdf_worker.py")
    try:
        # The parent owns cleanup even if extraction times out and kills the worker.
        with tempfile.TemporaryDirectory(prefix="bat-pdf-") as folder:
            process = subprocess.run(
                [sys.executable, "-I", str(worker), str(MAX_PDF_PAGES), str(MAX_TEXT_CHARS)],
                input=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=PDF_TIMEOUT_SECONDS,
                cwd=folder, env=child_environment(), creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
    except subprocess.TimeoutExpired as exc:
        raise _limit(f"PDF extraction exceeded {PDF_TIMEOUT_SECONDS} seconds.") from exc
    except OSError as exc:
        raise HarnessError("pdf_reader_unavailable", "The PDF reader needs its Python interpreter and a writable temporary folder.", "tool") from exc
    if process.returncode:
        raise _invalid("The PDF reader could not process this file. Re-export a text PDF and try again.")
    result = json.loads(process.stdout)
    if "error" in result:
        raise HarnessError(result["error"], result["message"], "tool")
    empty = []
    for page, text in enumerate(result["pages"], 1):
        if text:
            yield f"page {page}", text
        else:
            empty.append(str(page))
    if empty:
        pages = ", ".join(empty[:25]) + (" and more" if len(empty) > 25 else "")
        warnings.append(f"Pages without extractable text: {pages}. Use a searchable OCR copy for scanned pages.")


def _locations(data, ext, warnings):
    if ext in {".txt", ".md", ".csv"}:
        text = _decode(data)
        yield from _csv_rows(text) if ext == ".csv" else _text_lines(text)
    elif ext == ".pdf":
        yield from _pdf(data, warnings)
    else:
        if data.startswith(bytes.fromhex("d0cf11e0a1b11ae1")):
            raise HarnessError("document_encrypted", "Save an unencrypted, modern Office copy and try again.", "tool")
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            parts = _OfficeParts(archive)
            yield from _word(parts) if ext == ".docx" else _excel(parts)


def extract_document(workspace: Path, path: str) -> dict:
    """Return every citable item from one immutable byte snapshot, or a diagnostic."""
    root = Path(workspace).resolve()
    target = inside(root, path, must_exist=True)
    if not target.is_file():
        raise HarnessError("not_a_file", "Expected a regular workspace document.", "tool")
    ext = target.suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        message = {".doc": "Save this legacy Word file as .docx and try again.",
                   ".xls": "Save this legacy Excel file as .xlsx and try again."}.get(
                       ext, "Choose a .docx, .pdf, .csv, .xlsx, .txt or .md file.")
        raise HarnessError("unsupported_document", message, "tool")
    with target.open("rb") as source:
        data = source.read(MAX_DOCUMENT_BYTES + 1)
    if len(data) > MAX_DOCUMENT_BYTES:
        raise _limit("Workspace documents may be at most 16 MiB.")
    items = []
    warnings = []
    total = 0
    try:
        for location, text in _locations(data, ext, warnings):
            if not text.strip():
                continue
            total += len(text)
            count = (len(text) + MAX_ITEM_CHARS - 1) // MAX_ITEM_CHARS
            if total > MAX_TEXT_CHARS or len(items) + count > MAX_ITEMS:
                raise _limit("The extracted document exceeds 4 million characters or 20,000 items.")
            for part in range(count):
                start = part * MAX_ITEM_CHARS
                label = location if count == 1 else f"{location}, part {part + 1}"
                items.append({"location": label, "text": text[start:start + MAX_ITEM_CHARS]})
    except (ET.ParseError, zipfile.BadZipFile, zlib.error, ValueError, KeyError, NotImplementedError) as exc:
        raise _invalid("The document is damaged or uses an unsupported encoding. Export a fresh copy and retry.") from exc
    if not items:
        warnings.append("This document contains no non-empty text items.")
    return {"path": target.relative_to(root).as_posix(), "sha256": digest(data), "format": ext[1:],
            "items": items, "total_items": len(items), "warnings": warnings}


def read_document(workspace: Path, path: str, *, start: int = 1, limit: int = 30) -> dict:
    """Return a bounded preview. Both start and next_start count items from one."""
    if type(start) is not int or type(limit) is not int or start < 1 or not 1 <= limit <= MAX_READ_ITEMS:
        raise HarnessError("invalid_range", f"Use a positive start and a limit from 1 to {MAX_READ_ITEMS}.", "tool")
    result = extract_document(workspace, path)
    selected = []
    size = 0
    for item in result["items"][start - 1:start - 1 + limit]:
        if size + len(item["text"]) > MAX_READ_CHARS:
            break
        selected.append(item)
        size += len(item["text"])
    next_start = start + len(selected)
    result.update(items=selected, start=start, next_start=next_start if next_start <= result["total_items"] else None)
    return result
