"""Small python-docx helper layer used by build_reports.py."""
import re
import subprocess
import os
import tempfile

from docx import Document
from docx.enum.section import WD_ORIENT
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_TAB_ALIGNMENT, WD_TAB_LEADER, WD_BREAK
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor, Emu

NAVY = RGBColor(0x1F, 0x38, 0x64)
BLUE = RGBColor(0x2E, 0x75, 0xB6)
FONT = "Calibri"


def shade(cell_or_par_pr, hex_fill):
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), hex_fill)
    cell_or_par_pr.append(shd)


def set_cell_bg(cell, hex_fill):
    shade(cell._tc.get_or_add_tcPr(), hex_fill)


def set_cell_margins(table, top=40, bottom=40, left=70, right=70):
    tblPr = table._tbl.tblPr
    m = OxmlElement("w:tblCellMar")
    for k, v in (("top", top), ("left", left), ("bottom", bottom), ("right", right)):
        e = OxmlElement(f"w:{k}")
        e.set(qn("w:w"), str(v))
        e.set(qn("w:type"), "dxa")
        m.append(e)
    tblPr.append(m)


def repeat_header(row):
    trPr = row._tr.get_or_add_trPr()
    e = OxmlElement("w:tblHeader")
    e.set(qn("w:val"), "true")
    trPr.append(e)


def no_split(row):
    trPr = row._tr.get_or_add_trPr()
    e = OxmlElement("w:cantSplit")
    e.set(qn("w:val"), "true")
    trPr.append(e)


def add_field(run, instr):
    for t, txt in (("begin", None), (None, instr), ("end", None)):
        if t:
            fc = OxmlElement("w:fldChar")
            fc.set(qn("w:fldCharType"), t)
            run._r.append(fc)
        else:
            it = OxmlElement("w:instrText")
            it.set(qn("xml:space"), "preserve")
            it.text = txt
            run._r.append(it)


class Doc:
    def __init__(self, footer_text):
        self.d = Document()
        self.toc = []          # (level, text)
        self.toc_anchor = None
        s = self.d.sections[0]
        s.page_width, s.page_height = Inches(8.27), Inches(11.69)   # A4
        s.left_margin = s.right_margin = Inches(0.95)
        s.top_margin, s.bottom_margin = Inches(0.9), Inches(0.9)
        s.different_first_page_header_footer = True
        self._styles()
        fp = s.footer.paragraphs[0]
        fp.alignment = WD_ALIGN_PARAGRAPH.CENTER
        r = fp.add_run(footer_text + "   |   Page ")
        r.font.size = Pt(8.5)
        r.font.color.rgb = RGBColor(0x59, 0x59, 0x59)
        r2 = fp.add_run()
        r2.font.size = Pt(8.5)
        add_field(r2, "PAGE")
        self.width = 8.27 - 1.9

    def _styles(self):
        st = self.d.styles
        n = st["Normal"]
        n.font.name, n.font.size = FONT, Pt(11)
        n.element.rPr.rFonts.set(qn("w:eastAsia"), FONT)
        n.paragraph_format.space_after = Pt(6)
        n.paragraph_format.line_spacing = 1.12
        for name, size, color, before, after in (("Heading 1", 17, NAVY, 18, 8), ("Heading 2", 13.5, BLUE, 12, 5),
                                                  ("Heading 3", 11.5, NAVY, 9, 3)):
            h = st[name]
            h.font.name, h.font.size, h.font.bold, h.font.color.rgb = FONT, Pt(size), True, color
            h.element.rPr.rFonts.set(qn("w:ascii"), FONT)
            h.element.rPr.rFonts.set(qn("w:hAnsi"), FONT)
            h.paragraph_format.space_before, h.paragraph_format.space_after = Pt(before), Pt(after)
            h.paragraph_format.keep_with_next = True

    # ---- text ---------------------------------------------------------------------------
    def h(self, level, text, page_break=False):
        if page_break:
            self.page_break()
        p = self.d.add_heading(text, level)
        if level <= 2:
            self.toc.append((level, text))
        return p

    def p(self, text="", bold=False, italic=False, size=None, align=None, color=None, after=None, keep=False):
        para = self.d.add_paragraph()
        self._runs(para, text, bold, italic, size, color)
        if align == "center":
            para.alignment = WD_ALIGN_PARAGRAPH.CENTER
        elif align == "justify":
            para.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
        if after is not None:
            para.paragraph_format.space_after = Pt(after)
        if keep:
            para.paragraph_format.keep_with_next = True
        return para

    def _runs(self, para, text, bold=False, italic=False, size=None, color=None):
        """Supports **bold** and `code` inline markup."""
        for part in re.split(r"(\*\*[^*]+\*\*|`[^`]+`)", text):
            if not part:
                continue
            if part.startswith("**"):
                r = para.add_run(part[2:-2])
                r.bold = True
            elif part.startswith("`"):
                r = para.add_run(part[1:-1])
                r.font.name = "Courier New"
                r.font.size = Pt((size or 11) - 1.5)
                r._r.rPr.rFonts.set(qn("w:eastAsia"), "Courier New")
            else:
                r = para.add_run(part)
                r.bold = bold or None
            if italic:
                r.italic = True
            if size and not part.startswith("`"):
                r.font.size = Pt(size)
            if color:
                r.font.color.rgb = color

    def bullets(self, items, style="List Bullet", size=None):
        for it in items:
            para = self.d.add_paragraph(style=style)
            para.paragraph_format.space_after = Pt(2)
            self._runs(para, it, size=size)
        self.d.paragraphs[-1].paragraph_format.space_after = Pt(8)

    def numbered(self, items):
        self.bullets(items, "List Number")

    def code(self, text, size=8.5):
        for line in text.strip("\n").split("\n"):
            para = self.d.add_paragraph()
            para.paragraph_format.space_after = Pt(0)
            para.paragraph_format.line_spacing = 1.0
            para.paragraph_format.left_indent = Inches(0.1)
            shade(para._p.get_or_add_pPr(), "F2F2F2")
            r = para.add_run(line if line else " ")
            r.font.name, r.font.size = "Courier New", Pt(size)
            r._r.rPr.rFonts.set(qn("w:eastAsia"), "Courier New")
        self.d.paragraphs[-1].paragraph_format.space_after = Pt(8)

    def page_break(self):
        self.d.add_paragraph().add_run().add_break(WD_BREAK.PAGE)
        # drop the empty spacing paragraph's extra space
        self.d.paragraphs[-1].paragraph_format.space_after = Pt(0)

    # ---- tables -------------------------------------------------------------------------
    def table(self, headers, rows, widths, size=9.5, header_fill="1F3864", zebra=True, bold_first_col=False,
              align_center_cols=()):
        t = self.d.add_table(rows=1, cols=len(headers))
        t.style = "Table Grid"
        t.alignment = WD_TABLE_ALIGNMENT.CENTER
        t.autofit = False
        set_cell_margins(t)
        for i, htxt in enumerate(headers):
            c = t.rows[0].cells[i]
            c.width = Inches(widths[i])
            set_cell_bg(c, header_fill)
            c.paragraphs[0].paragraph_format.space_after = Pt(0)
            r = c.paragraphs[0].add_run(htxt)
            r.bold, r.font.size, r.font.color.rgb = True, Pt(size), RGBColor(255, 255, 255)
        repeat_header(t.rows[0])
        for i, w in enumerate(widths):
            t.columns[i].width = Inches(w)
        for ri, row in enumerate(rows):
            cells = t.add_row().cells
            no_split(t.rows[-1])
            for i, val in enumerate(row):
                c = cells[i]
                c.width = Inches(widths[i])
                par = c.paragraphs[0]
                par.paragraph_format.space_after = Pt(0)
                par.paragraph_format.line_spacing = 1.0
                txt = str(val)
                fill = None
                if txt == "PASS":
                    fill = "E2EFD9"
                elif txt == "FAIL":
                    fill = "F8CBAD"
                elif zebra and ri % 2 == 1:
                    fill = "F5F8FC"
                if fill:
                    set_cell_bg(c, fill)
                self._runs(par, txt, bold=(bold_first_col and i == 0) or txt in ("PASS", "FAIL"), size=size)
                if i in align_center_cols:
                    par.alignment = WD_ALIGN_PARAGRAPH.CENTER
        sp = self.d.add_paragraph()
        sp.paragraph_format.space_after = Pt(4)
        return t

    def kv_table(self, rows, widths=(1.9, 4.4), size=10):
        t = self.d.add_table(rows=0, cols=2)
        t.style = "Table Grid"
        t.alignment = WD_TABLE_ALIGNMENT.CENTER
        set_cell_margins(t, 60, 60, 90, 90)
        t.autofit = False
        for i, w in enumerate(widths):
            t.columns[i].width = Inches(w)
        for k, v in rows:
            cells = t.add_row().cells
            cells[0].width, cells[1].width = Inches(widths[0]), Inches(widths[1])
            set_cell_bg(cells[0], "DEEAF6")
            for c, txt, b in ((cells[0], k, True), (cells[1], v, False)):
                c.paragraphs[0].paragraph_format.space_after = Pt(0)
                self._runs(c.paragraphs[0], txt, bold=b, size=size)
        self.d.add_paragraph().paragraph_format.space_after = Pt(2)

    # ---- images -------------------------------------------------------------------------
    def image(self, path, caption, width=None):
        from PIL import Image
        w_in = min(width or self.width, self.width)
        with Image.open(path) as im:
            px_w, px_h = im.size
        # keep tall images within one page
        h_in = w_in * px_h / px_w
        if h_in > 8.3:
            w_in = w_in * 8.3 / h_in
        para = self.d.add_paragraph()
        para.alignment = WD_ALIGN_PARAGRAPH.CENTER
        para.paragraph_format.keep_with_next = True
        para.paragraph_format.space_after = Pt(2)
        para.add_run().add_picture(path, width=Inches(w_in))
        cap = self.d.add_paragraph()
        cap.alignment = WD_ALIGN_PARAGRAPH.CENTER
        r = cap.add_run(caption)
        r.italic, r.font.size = True, Pt(9)
        r.font.color.rgb = RGBColor(0x40, 0x40, 0x40)
        cap.paragraph_format.space_after = Pt(10)

    def placeholder(self, title, lines):
        t = self.d.add_table(rows=1, cols=1)
        t.style = "Table Grid"
        t.alignment = WD_TABLE_ALIGNMENT.CENTER
        set_cell_margins(t, 90, 90, 140, 140)
        c = t.rows[0].cells[0]
        c.width = Inches(self.width)
        set_cell_bg(c, "FFF2CC")
        c.paragraphs[0].paragraph_format.space_after = Pt(2)
        self._runs(c.paragraphs[0], title, bold=True, size=10)
        for ln in lines:
            par = c.add_paragraph()
            par.paragraph_format.space_after = Pt(1)
            self._runs(par, ln, size=9.5)
        self.d.add_paragraph().paragraph_format.space_after = Pt(4)

    def shot_box(self, sid, title, hint, height_in=1.9):
        """Empty framed box (fixed height) where the student pastes a screenshot."""
        t = self.d.add_table(rows=1, cols=1)
        t.style = "Table Grid"
        t.alignment = WD_TABLE_ALIGNMENT.CENTER
        row = t.rows[0]
        trPr = row._tr.get_or_add_trPr()
        h = OxmlElement("w:trHeight")
        h.set(qn("w:val"), str(int(height_in * 1440)))
        h.set(qn("w:hRule"), "atLeast")
        trPr.append(h)
        no_split(row)
        c = row.cells[0]
        c.width = Inches(self.width)
        set_cell_bg(c, "FFFBEA")
        tcPr = c._tc.get_or_add_tcPr()
        va = OxmlElement("w:vAlign")
        va.set(qn("w:val"), "center")
        tcPr.append(va)
        p1 = c.paragraphs[0]
        p1.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p1.paragraph_format.space_after = Pt(2)
        self._runs(p1, f"[ Insert screenshot {sid} here ]", bold=True, size=11, color=RGBColor(0x9C, 0x65, 0x00))
        p2 = c.add_paragraph()
        p2.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p2.paragraph_format.space_after = Pt(0)
        self._runs(p2, hint, size=9.5, color=RGBColor(0x59, 0x59, 0x59))
        cap = self.d.add_paragraph()
        cap.alignment = WD_ALIGN_PARAGRAPH.CENTER
        r = cap.add_run(f"Screenshot {sid}: {title}")
        r.italic, r.font.size = True, Pt(9)
        cap.paragraph_format.space_after = Pt(10)

    # ---- table of contents (manual, two-pass so page numbers are real) ----------------------
    def toc_placeholder(self):
        self.toc_anchor = self.d.add_paragraph()   # marker paragraph; entries inserted before it later

    def fill_toc(self, pages: dict, toc_reserved: int):
        anchor = self.toc_anchor._p
        for level, text in self.toc:
            para = self.d.add_paragraph()
            pf = para.paragraph_format
            pf.space_after = Pt(2 if level == 2 else 3)
            pf.space_before = Pt(5 if level == 1 else 0)
            pf.left_indent = Inches(0.0 if level == 1 else 0.3)
            pf.tab_stops.add_tab_stop(Inches(self.width), WD_TAB_ALIGNMENT.RIGHT, WD_TAB_LEADER.DOTS)
            r = para.add_run(text + "\t" + str(pages.get(text, "")))
            r.bold = level == 1
            r.font.size = Pt(10.5 if level == 1 else 10)
            anchor.addprevious(para._p)
        anchor.getparent().remove(anchor)

    def save(self, path):
        self.d.save(path)


def title_page(doc: Doc, kicker, title, subtitle, rows, note=None):
    d = doc.d
    for _ in range(2):
        doc.p("", after=14)
    doc.p("THE UNIVERSITY OF FAISALABAD (TUF)", bold=True, size=15, align="center", color=NAVY, after=2)
    doc.p("Amin Campus  |  Saleem Campus", size=11, align="center", after=2)
    doc.p("Program: BSAI-7A / BSAI-7C", size=11, align="center", after=36)
    doc.p(kicker, bold=True, size=12, align="center", color=BLUE, after=6)
    doc.p(title, bold=True, size=25, align="center", color=NAVY, after=8)
    doc.p(subtitle, italic=True, size=13, align="center", after=34)
    doc.kv_table(rows, widths=(2.0, 4.3), size=11)
    if note:
        doc.p("")
        doc.p(note, italic=True, size=9.5, align="center", color=RGBColor(0x59, 0x59, 0x59))


def pdf_page_texts(docx_path):
    outdir = tempfile.mkdtemp()
    subprocess.run(["soffice", "--headless", "--convert-to", "pdf", "--outdir", outdir, docx_path],
                   check=True, capture_output=True, timeout=180)
    pdf = os.path.join(outdir, os.path.splitext(os.path.basename(docx_path))[0] + ".pdf")
    out = subprocess.run(["pdftotext", "-layout", pdf, "-"], capture_output=True, text=True, check=True).stdout
    return pdf, out.split("\f")


def find_pages(pages_text, headings, start_page):
    """First page (1-based) >= start_page whose text has a line equal to the heading text."""
    found = {}
    for _lvl, text in headings:
        key = re.sub(r"\s+", " ", text).strip()
        for i in range(start_page - 1, len(pages_text)):
            lines = [re.sub(r"\s+", " ", l).strip() for l in pages_text[i].split("\n")]
            if key in lines:
                found[text] = i + 1
                break
    return found
