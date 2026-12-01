import codecs
import hashlib
import io
from zipfile import ZIP_DEFLATED, ZipFile

import pytest

from agent_harness.errors import HarnessError
from agent_harness.runtime import documents


W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
X = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
P = "http://schemas.openxmlformats.org/package/2006/relationships"


def office_file(path, parts):
    with ZipFile(path, "w", compression=ZIP_DEFLATED) as archive:
        for name, value in parts.items():
            archive.writestr(name, value)
    return path


def pdf_bytes(*page_streams):
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Count %d /Kids [%s] >>" % (
            len(page_streams), b" ".join(b"%d 0 R" % (4 + 2*i) for i in range(len(page_streams)))),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    for i, stream in enumerate(page_streams):
        objects.append(b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 500 500] "
                       b"/Resources << /Font << /F1 3 0 R >> >> /Contents %d 0 R >>" % (5 + 2*i))
        objects.append(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
    output = io.BytesIO(b"%PDF-1.4\n")
    output.seek(0, 2)
    offsets = []
    for i, obj in enumerate(objects, 1):
        offsets.append(output.tell())
        output.write(b"%d 0 obj\n" % i + obj + b"\nendobj\n")
    startxref = output.tell()
    output.write(b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1))
    for offset in offsets:
        output.write(b"%010d 00000 n \n" % offset)
    output.write(b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n"
                 % (len(objects) + 1, startxref))
    return output.getvalue()


def workbook_parts(date1904="0"):
    workbook = f'''<workbook xmlns="{X}" xmlns:r="{R}">
      <workbookPr date1904="{date1904}"/><sheets>
      <sheet name="Team's Plan" sheetId="1" r:id="s1"/>
      <sheet name="Data" sheetId="2" r:id="s2"/></sheets></workbook>'''
    rels = f'''<Relationships xmlns="{P}">
      <Relationship Id="s1" Type="{R}/worksheet" Target="/xl/worksheets/one.xml"/>
      <Relationship Id="s2" Type="{R}/worksheet" Target="worksheets/two.xml"/>
      <Relationship Id="ss" Type="{R}/sharedStrings" Target="strings.xml"/>
      <Relationship Id="st" Type="{R}/styles" Target="styles.xml"/>
      <Relationship Id="unused" Type="{R}/externalLink" TargetMode="External"
       Target="https://example.invalid/never-follow"/></Relationships>'''
    shared = f'''<sst xmlns="{X}"><si><r><t>Hello </t></r><r><t>world</t></r>
      <rPh sb="0" eb="1"><t>phonetic reading</t></rPh></si></sst>'''
    styles = f'''<styleSheet xmlns="{X}"><numFmts count="1"><numFmt numFmtId="164"
      formatCode="yyyy-mm-dd hh:mm"/></numFmts><cellXfs count="4"><xf numFmtId="0"/>
      <xf numFmtId="14"/><xf numFmtId="164"/><xf numFmtId="20"/></cellXfs></styleSheet>'''
    one = f'''<worksheet xmlns="{X}"><sheetData><row r="5"><c r="B5" t="s"><v>0</v></c>
      <c r="D5" t="b"><v>1</v></c><c r="F5" t="inlineStr"><is><t>Risk</t></is></c>
      <c r="G5"><f>1+1</f><v>2</v></c><c r="I5" t="e"><v>#N/A</v></c></row>
      <row r="9"><c r="A9" s="1"><v>44927</v></c><c r="B9" s="2"><v>44927.5</v></c>
      <c r="C9" s="3"><v>0.25</v></c><c r="D9" t="d"><v>2024-06-01</v></c>
      <c r="E9"><f>SUM(B1:B2)</f></c></row></sheetData></worksheet>'''
    two = f'''<worksheet xmlns="{X}"><sheetData><row><c t="str"><v>second sheet</v></c>
      <c><v>-18.75</v></c></row></sheetData></worksheet>'''
    return {"xl/workbook.xml": workbook, "xl/_rels/workbook.xml.rels": rels,
            "xl/strings.xml": shared, "xl/styles.xml": styles,
            "xl/worksheets/one.xml": one, "xl/worksheets/two.xml": two}


def test_docx_content_order_runs_wrapped_paragraphs_and_table_rows(tmp_path):
    part = f'''<w:document xmlns:w="{W}"><w:body>
      <w:p><w:r><w:t>Two </w:t></w:r><w:hyperlink><w:r><w:t>runs</w:t><w:tab/>
      <w:t>together</w:t></w:r></w:hyperlink></w:p><w:p/>
      <w:tbl><w:tr><w:tc><w:p><w:r><w:t>Column A</w:t></w:r></w:p></w:tc>
      <w:tc><w:p><w:r><w:t>42</w:t></w:r></w:p></w:tc></w:tr></w:tbl>
      <w:sdt><w:sdtContent><w:p><w:r><w:t>Last</w:t></w:r></w:p></w:sdtContent></w:sdt>
      </w:body></w:document>'''
    file = office_file(tmp_path / "Review.docx", {"word/document.xml": part})
    result = documents.extract_document(tmp_path, file.name)
    assert result["path"] == "Review.docx"
    assert result["sha256"] == hashlib.sha256(file.read_bytes()).hexdigest()
    assert result["items"] == [
        {"location": "paragraph 1", "text": "Two runs\ttogether"},
        {"location": "table 1 row 1", "text": "Column A | 42"},
        {"location": "paragraph 3", "text": "Last"},
    ]


def test_word_formatting_tab_stop_is_not_text_and_deleted_move_is_hidden(tmp_path):
    part = f'''<w:document xmlns:w="{W}"><w:body><w:p><w:pPr><w:tabs>
      <w:tab w:val="left" w:pos="720"/></w:tabs></w:pPr><w:moveFrom><w:r><w:t>Old</w:t>
      </w:r></w:moveFrom><w:r><w:t>Current</w:t><w:tab/><w:t>text</w:t></w:r></w:p>
      </w:body></w:document>'''
    file = office_file(tmp_path / "tabstops.docx", {"word/document.xml": part})
    assert documents.extract_document(tmp_path, file.name)["items"] == [
        {"location": "paragraph 1", "text": "Current\ttext"}]


def test_xlsx_sheet_order_sparse_cells_types_dates_and_formulas(tmp_path):
    file = office_file(tmp_path / "review.xlsx", workbook_parts())
    result = documents.extract_document(tmp_path, file.name)
    assert [item["location"] for item in result["items"]] == [
        "'Team''s Plan'!B5:I5", "'Team''s Plan'!A9:E9", "'Data'!A1:B1"]
    first, dates, second = [item["text"] for item in result["items"]]
    for value in ("B5: Hello world", "D5: TRUE", "F5: Risk", "G5:", "=1+1", "2", "I5: #N/A"):
        assert value in first
    assert "phonetic reading" not in first
    for value in ("A9: 2023-01-01", "B9: 2023-01-01T12:00:00", "C9: 06:00:00",
                  "D9: 2024-06-01", "=SUM(B1:B2)"):
        assert value in dates
    assert second == "A1: second sheet | B1: -18.75"
    office_file(file, workbook_parts("1"))
    assert "A9: 2027-01-02" in documents.extract_document(tmp_path, file.name)["items"][1]["text"]


@pytest.mark.parametrize("encoding,delim", [("utf-8-sig", ","), ("utf-16", ";"), ("utf-8", "\t")])
def test_csv_bom_delimiter_quoted_multiline_and_blank_column(tmp_path, encoding, delim):
    file = tmp_path / "records.CSV"
    text = f'Name{delim}Unused{delim}Comment\r\n"A{delim}B"{delim}{delim}"A ""note""\nnext"\r\n'
    file.write_bytes(text.encode(encoding))
    result = documents.read_document(tmp_path, file.name, limit=1)
    assert result["items"] == [{"location": "row 1", "text": "A: Name | B: Unused | C: Comment"}]
    assert result["next_start"] == 2
    last = documents.read_document(tmp_path, file.name, start=2)
    assert last["items"] == [{"location": "row 2", "text": f'A: A{delim}B | C: A "note"\nnext'}]
    assert last["total_items"] == 2 and last["next_start"] is None
    assert documents.read_document(tmp_path, file.name, start=3)["items"] == []


@pytest.mark.parametrize("extension", [".md", ".txt"])
def test_text_locations_preserve_blank_source_lines_and_markdown_indentation(tmp_path, extension):
    file = tmp_path / ("procedure" + extension)
    file.write_bytes("# 会议\r\n\r\n  - étape\r\n".encode("utf-8-sig"))
    result = documents.extract_document(tmp_path, file.name)
    assert result["items"] == [
        {"location": "line 1", "text": "# 会议"}, {"location": "line 3", "text": "  - étape"}]
    assert result["format"] == extension[1:]


def test_csv_excel_separator_directive_and_empty_file(tmp_path):
    file = tmp_path / "records.csv"
    file.write_text('sep=;\nName;Value\na;1\n', encoding="utf-8")
    assert documents.read_document(tmp_path, file.name)["items"][1] == {
        "location": "row 2", "text": "A: a | B: 1"}
    file.write_bytes(b"")
    result = documents.read_document(tmp_path, file.name)
    assert result["items"] == [] and result["warnings"] and result["next_start"] is None


def test_corrupted_bundled_parser_fails_before_import(tmp_path, monkeypatch):
    import base64
    from agent_harness.runtime import pdf_worker
    monkeypatch.setattr(pdf_worker.importlib.metadata, "version", lambda name: "0")
    monkeypatch.setattr(pdf_worker, "VENDOR", tmp_path)
    (tmp_path / (pdf_worker.WHEEL + ".b64")).write_bytes(base64.b64encode(b"damaged wheel"))
    result = pdf_worker._run(b"", 1, 100, tmp_path)
    assert result["error"] == "pdf_reader_unavailable"


def test_pdf_offline_text_and_page_locations_including_blank_page(tmp_path):
    file = tmp_path / "pages.pdf"
    file.write_bytes(pdf_bytes(b"BT /F1 12 Tf 50 50 Td (First page) Tj ET",
                               b"", b"BT /F1 12 Tf 50 50 Td (Last page) Tj ET"))
    result = documents.extract_document(tmp_path, file.name)
    assert result["items"] == [{"location": "page 1", "text": "First page"},
                               {"location": "page 3", "text": "Last page"}]
    assert "2" in " ".join(result["warnings"])
    file.write_bytes(pdf_bytes(b"q 0 0 10 10 re f Q"))
    with pytest.raises(HarnessError, match="OCR") as error:
        documents.read_document(tmp_path, file.name)
    assert error.value.code == "document_needs_ocr"


def test_no_silent_truncation_or_duplicate_locations_and_bounded_preview(tmp_path, monkeypatch):
    file = tmp_path / "large.csv"
    file.write_text("column\n" + "x"*4500 + "\n" + ("y"*1995 + "\n")*18, encoding="utf-8")
    full = documents.extract_document(tmp_path, file.name)
    assert len({item["location"] for item in full["items"]}) == len(full["items"])
    assert "".join(i["text"] for i in full["items"] if i["location"].startswith("row 2,")) == "A: " + "x"*4500
    first = documents.read_document(tmp_path, file.name)
    assert first["next_start"] and sum(len(i["text"]) for i in first["items"]) <= documents.MAX_READ_CHARS
    second = documents.read_document(tmp_path, file.name, start=first["next_start"])
    assert first["items"] + second["items"] == full["items"]
    monkeypatch.setattr(documents, "MAX_TEXT_CHARS", 8000)
    with pytest.raises(HarnessError) as error:
        documents.extract_document(tmp_path, file.name)
    assert error.value.code == "document_limit"


@pytest.mark.parametrize("name,code", [("../outside.pdf", "path_denied"), (".git/x.csv", "path_denied"),
                                       (".env/secret.docx", "path_denied"), ("absent.pdf", "file_not_found")])
def test_workspace_boundary(tmp_path, name, code):
    with pytest.raises(HarnessError) as error:
        documents.read_document(tmp_path, name)
    assert error.value.code == code


@pytest.mark.parametrize("name,clue", [("binary.doc", ".docx"), ("binary.xls", ".xlsx")])
def test_legacy_conversion_guidance(tmp_path, name, clue):
    (tmp_path / name).write_bytes(b"legacy")
    with pytest.raises(HarnessError) as error:
        documents.read_document(tmp_path, name)
    assert error.value.code == "unsupported_document" and clue in error.value.message


def test_unsafe_xml_and_size_limits(tmp_path, monkeypatch):
    file = tmp_path / "unsafe.docx"
    xml = f'<!DOCTYPE w:document [<!ENTITY odd "sample">]><w:document xmlns:w="{W}"><w:body/></w:document>'
    office_file(file, {"word/document.xml": codecs.BOM_UTF16_LE + xml.encode("utf-16-le")})
    with pytest.raises(HarnessError) as error:
        documents.read_document(tmp_path, file.name)
    assert error.value.code == "invalid_document"
    monkeypatch.setattr(documents, "MAX_XML_BYTES", 32)
    with pytest.raises(HarnessError) as error:
        documents.extract_document(tmp_path, file.name)
    assert error.value.code == "document_limit"


def test_external_worksheet_and_malformed_input_are_actionable(tmp_path):
    parts = workbook_parts()
    parts["xl/_rels/workbook.xml.rels"] = parts["xl/_rels/workbook.xml.rels"].replace(
        'Target="/xl/worksheets/one.xml"', 'TargetMode="External" Target="https://example.invalid/data.xml"')
    file = office_file(tmp_path / "external.xlsx", parts)
    with pytest.raises(HarnessError) as error:
        documents.extract_document(tmp_path, file.name)
    assert error.value.code == "invalid_document"
    file.write_bytes(b"not an Excel file")
    with pytest.raises(HarnessError) as error:
        documents.extract_document(tmp_path, file.name)
    assert error.value.code == "invalid_document"


@pytest.mark.parametrize("start,limit", [(0, 1), (1, 0), (1, 61), (True, 1)])
def test_invalid_preview_range(tmp_path, start, limit):
    (tmp_path / "data.csv").write_text("test", encoding="utf-8")
    with pytest.raises(HarnessError) as error:
        documents.read_document(tmp_path, "data.csv", start=start, limit=limit)
    assert error.value.code == "invalid_range"
