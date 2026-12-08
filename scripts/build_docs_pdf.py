"""Qaulium Studio - Complete Documentation to PDF Generator.

Compiles all documentation into a publication-grade PDF manual with:
- Professional cover page
- Table of Contents
- Section dividers
- Headings, styled paragraphs, code blocks with syntax styling
- Clean tables with auto-wrapped text and alternating backgrounds
- Styled callouts (info, warning, tip)
- High-resolution embedded diagrams/screenshots
- Page numbers (Page X of Y) with running header & footer
"""

import html
import os
import re
import sys
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.pdfgen import canvas
from reportlab.platypus import (
    HRFlowable,
    Image,
    KeepTogether,
    PageBreak,
    Paragraph,
    Preformatted,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)


class NumberedCanvas(canvas.Canvas):
    """Two-pass canvas to dynamically compute and render total page count."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._saved_page_states = []

    def showPage(self):
        self._saved_page_states.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        num_pages = len(self._saved_page_states)
        for state in self._saved_page_states:
            self.__dict__.update(state)
            self.draw_page_decorations(num_pages)
            super().showPage()
        super().save()

    def draw_page_decorations(self, page_count):
        if self._pageNumber == 1:
            # Suppress headers and footers on the cover page
            return

        self.saveState()
        self.setFont("Helvetica", 8)
        self.setFillColor(colors.HexColor("#64748b"))

        # Running Header
        self.drawString(
            40,
            11 * 72 - 30,
            "Qaulium Studio — Platform Documentation & Architectural Manual",
        )
        self.setStrokeColor(colors.HexColor("#e2e8f0"))
        self.setLineWidth(0.5)
        self.line(40, 11 * 72 - 34, 8.5 * 72 - 40, 11 * 72 - 34)

        # Running Footer
        self.line(40, 38, 8.5 * 72 - 40, 38)
        self.drawString(40, 26, "© Qaulium AI · All Rights Reserved")
        page_str = f"Page {self._pageNumber} of {page_count}"
        self.drawRightString(8.5 * 72 - 40, 26, page_str)
        self.restoreState()


def get_styles():
    base_styles = getSampleStyleSheet()

    styles = {
        "CoverTitle": ParagraphStyle(
            "CoverTitle",
            parent=base_styles["Title"],
            fontName="Helvetica-Bold",
            fontSize=32,
            leading=38,
            textColor=colors.HexColor("#0f172a"),
            alignment=0,
            spaceAfter=12,
        ),
        "CoverSubtitle": ParagraphStyle(
            "CoverSubtitle",
            parent=base_styles["Normal"],
            fontName="Helvetica",
            fontSize=14,
            leading=20,
            textColor=colors.HexColor("#0284c7"),
            spaceAfter=24,
        ),
        "CoverMeta": ParagraphStyle(
            "CoverMeta",
            parent=base_styles["Normal"],
            fontName="Helvetica",
            fontSize=10,
            leading=16,
            textColor=colors.HexColor("#475569"),
        ),
        "PartBanner": ParagraphStyle(
            "PartBanner",
            parent=base_styles["Heading1"],
            fontName="Helvetica-Bold",
            fontSize=22,
            leading=26,
            textColor=colors.HexColor("#ffffff"),
            alignment=1,
            spaceAfter=0,
        ),
        "H1": ParagraphStyle(
            "H1",
            parent=base_styles["Heading1"],
            fontName="Helvetica-Bold",
            fontSize=18,
            leading=22,
            textColor=colors.HexColor("#0f172a"),
            spaceBefore=16,
            spaceAfter=8,
            keepWithNext=True,
        ),
        "H2": ParagraphStyle(
            "H2",
            parent=base_styles["Heading2"],
            fontName="Helvetica-Bold",
            fontSize=13,
            leading=17,
            textColor=colors.HexColor("#1e293b"),
            spaceBefore=12,
            spaceAfter=6,
            keepWithNext=True,
        ),
        "H3": ParagraphStyle(
            "H3",
            parent=base_styles["Heading3"],
            fontName="Helvetica-Bold",
            fontSize=11,
            leading=15,
            textColor=colors.HexColor("#334155"),
            spaceBefore=8,
            spaceAfter=4,
            keepWithNext=True,
        ),
        "Body": ParagraphStyle(
            "Body",
            parent=base_styles["Normal"],
            fontName="Helvetica",
            fontSize=9,
            leading=13.5,
            textColor=colors.HexColor("#1e293b"),
            spaceAfter=6,
        ),
        "Bullet": ParagraphStyle(
            "Bullet",
            parent=base_styles["Normal"],
            fontName="Helvetica",
            fontSize=9,
            leading=13,
            textColor=colors.HexColor("#1e293b"),
            leftIndent=14,
            spaceAfter=3,
        ),
        "CodeText": ParagraphStyle(
            "CodeText",
            fontName="Courier",
            fontSize=7.5,
            leading=9.5,
            textColor=colors.HexColor("#0f172a"),
        ),
        "TableHead": ParagraphStyle(
            "TableHead",
            fontName="Helvetica-Bold",
            fontSize=8,
            leading=10.5,
            textColor=colors.HexColor("#ffffff"),
        ),
        "TableCell": ParagraphStyle(
            "TableCell",
            fontName="Helvetica",
            fontSize=7.5,
            leading=10,
            textColor=colors.HexColor("#1e293b"),
        ),
        "CalloutText": ParagraphStyle(
            "CalloutText",
            fontName="Helvetica",
            fontSize=8.5,
            leading=12,
            textColor=colors.HexColor("#1e293b"),
        ),
        "CalloutTitle": ParagraphStyle(
            "CalloutTitle",
            fontName="Helvetica-Bold",
            fontSize=9,
            leading=12,
            textColor=colors.HexColor("#0284c7"),
            spaceAfter=2,
        ),
        "TOCItem": ParagraphStyle(
            "TOCItem",
            fontName="Helvetica",
            fontSize=9,
            leading=13,
            textColor=colors.HexColor("#1e293b"),
            spaceAfter=2,
        ),
        "TOCPart": ParagraphStyle(
            "TOCPart",
            fontName="Helvetica-Bold",
            fontSize=10,
            leading=14,
            textColor=colors.HexColor("#0284c7"),
            spaceBefore=6,
            spaceAfter=3,
        ),
    }
    return styles


def clean_markdown_inline(text):
    """Convert standard markdown inline syntax to ReportLab Paragraph XML safely."""
    if not text:
        return ""

    # 1. Protect inline code spans so internal underscores/asterisks aren't converted to italics/bold
    code_spans = []

    def save_code(m):
        code_spans.append(m.group(1))
        return f"__CODESPAN_{len(code_spans) - 1}__"

    text = re.sub(r"`([^`]+)`", save_code, text)

    # 2. XML escape all remaining text
    text = html.escape(text, quote=False)

    # 3. Bold + Italic: ***text*** or ___text___
    text = re.sub(r"\*\*\*(.*?)\*\*\*", r"<b><i>\1</i></b>", text, flags=re.DOTALL)

    # 4. Bold: **text**
    text = re.sub(r"\*\*(.*?)\*\*", r"<b>\1</b>", text, flags=re.DOTALL)

    # 5. Italic: *text* or isolated _text_
    text = re.sub(r"\*(.*?)\*", r"<i>\1</i>", text, flags=re.DOTALL)
    text = re.sub(r"(?<!\w)_(.*?)_(?!\w)", r"<i>\1</i>", text, flags=re.DOTALL)

    # 6. Links: [text](url)
    text = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r'<font color="#0284c7"><u>\1</u></font>', text)

    # 7. Strikethrough: ~~text~~
    text = re.sub(r"~~(.*?)~~", r"<strike>\1</strike>", text)

    # 8. Restore code spans cleanly
    for idx, raw_code in enumerate(code_spans):
        esc_code = html.escape(raw_code, quote=False)
        text = text.replace(f"__CODESPAN_{idx}__", f'<font face="Courier" color="#0369a1">{esc_code}</font>')

    return text


def safe_paragraph(raw_text, style):
    """Creates a ReportLab Paragraph safely, falling back to clean text if XML parsing fails."""
    formatted = clean_markdown_inline(raw_text)
    try:
        return Paragraph(formatted, style)
    except Exception:
        # Fallback without inline tags
        plain = html.escape(re.sub(r"[`*_~]", "", raw_text))
        return Paragraph(plain, style)


def parse_markdown_to_flowables(
    md_content, file_path, base_docs_dir, styles, max_width=532
):
    """Parses markdown text into an ordered list of ReportLab Flowables."""
    flowables = []

    # Strip YAML frontmatter
    md_content = re.sub(
        r"^---\s*\n.*?\n---\s*\n", "", md_content, flags=re.DOTALL
    )

    # Normalize line endings
    md_content = md_content.replace("\r\n", "\n").replace("\r", "\n")

    lines = md_content.split("\n")
    i = 0
    total_lines = len(lines)

    while i < total_lines:
        line = lines[i]

        # 1. Blank lines
        if not line.strip():
            i += 1
            continue

        # 2. Fenced Code Blocks (``` or ~~~)
        code_match = re.match(r"^```(\w*)", line.strip())
        if code_match:
            lang = code_match.group(1) or "code"
            code_lines = []
            i += 1
            while i < total_lines and not lines[i].strip().startswith("```"):
                code_lines.append(lines[i])
                i += 1
            i += 1  # Skip closing ```

            code_text = "\n".join(code_lines)
            if not code_text.strip():
                continue

            # Format code block inside a table with background
            p_code = Preformatted(
                html.escape(code_text),
                styles["CodeText"],
                maxLineLength=95,
            )
            t_code = Table([[p_code]], colWidths=[max_width])
            t_code.setStyle(
                TableStyle(
                    [
                        (
                            "BACKGROUND",
                            (0, 0),
                            (-1, -1),
                            colors.HexColor("#f8fafc"),
                        ),
                        (
                            "BOX",
                            (0, 0),
                            (-1, -1),
                            0.75,
                            colors.HexColor("#cbd5e1"),
                        ),
                        ("LEFTPADDING", (0, 0), (-1, -1), 8),
                        ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                        ("TOPPADDING", (0, 0), (-1, -1), 6),
                        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                    ]
                )
            )
            flowables.append(Spacer(1, 4))
            flowables.append(t_code)
            flowables.append(Spacer(1, 6))
            continue

        # 3. VitePress Callouts (::: info, ::: warning, ::: tip, etc.)
        callout_match = re.match(r"^:::\s*(\w+)(.*)", line.strip())
        if callout_match:
            kind = callout_match.group(1).lower()
            callout_title = (
                callout_match.group(2).strip() or kind.capitalize()
            )
            callout_lines = []
            i += 1
            while i < total_lines and not lines[i].strip().startswith(":::"):
                callout_lines.append(lines[i])
                i += 1
            i += 1  # Skip closing :::

            border_color = colors.HexColor(
                "#0284c7"
                if kind in ("info", "note")
                else "#f59e0b"
                if kind in ("warning", "caution", "danger")
                else "#10b981"
            )
            bg_color = colors.HexColor(
                "#f0f9ff"
                if kind in ("info", "note")
                else "#fffbeb"
                if kind in ("warning", "caution", "danger")
                else "#f0fdf4"
            )

            c_flowables = [
                safe_paragraph(
                    f"<b>{html.escape(callout_title)}</b>",
                    styles["CalloutTitle"],
                ),
                Spacer(1, 2),
            ]
            c_body = "\n".join(callout_lines).strip()
            for p_chunk in c_body.split("\n\n"):
                if p_chunk.strip():
                    c_flowables.append(
                        safe_paragraph(p_chunk.strip(), styles["CalloutText"])
                    )

            t_callout = Table([[c_flowables]], colWidths=[max_width])
            t_callout.setStyle(
                TableStyle(
                    [
                        ("BACKGROUND", (0, 0), (-1, -1), bg_color),
                        ("LINELEFT", (0, 0), (0, -1), 3.5, border_color),
                        (
                            "BOX",
                            (0, 0),
                            (-1, -1),
                            0.5,
                            colors.HexColor("#e2e8f0"),
                        ),
                        ("LEFTPADDING", (0, 0), (-1, -1), 10),
                        ("RIGHTPADDING", (0, 0), (-1, -1), 10),
                        ("TOPPADDING", (0, 0), (-1, -1), 6),
                        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                    ]
                )
            )
            flowables.append(Spacer(1, 4))
            flowables.append(t_callout)
            flowables.append(Spacer(1, 6))
            continue

        # 4. Tables (| col1 | col2 |)
        if line.strip().startswith("|") and line.strip().endswith("|"):
            table_raw_rows = []
            while (
                i < total_lines
                and lines[i].strip().startswith("|")
                and lines[i].strip().endswith("|")
            ):
                table_raw_rows.append(lines[i].strip())
                i += 1

            if len(table_raw_rows) >= 2:
                # Parse markdown table
                parsed_rows = []
                is_header = True
                for r_idx, r_text in enumerate(table_raw_rows):
                    # Check for delimiter row: |---|---|
                    if re.match(r"^\|(\s*:?-+:?\s*\|)+$", r_text):
                        is_header = False
                        continue
                    cols = [
                        c.strip()
                        for c in r_text.strip("|").split("|")
                    ]
                    row_cells = []
                    for c in cols:
                        st = (
                            styles["TableHead"]
                            if (r_idx == 0 and is_header)
                            else styles["TableCell"]
                        )
                        row_cells.append(safe_paragraph(c, st))
                    parsed_rows.append(row_cells)

                if parsed_rows:
                    num_cols = max(len(r) for r in parsed_rows)
                    # Equalize row lengths
                    for r in parsed_rows:
                        while len(r) < num_cols:
                            r.append(safe_paragraph("", styles["TableCell"]))

                    col_w = max_width / max(1, num_cols)
                    col_widths = [col_w] * num_cols

                    t_md = Table(parsed_rows, colWidths=col_widths)
                    t_style = [
                        (
                            "BACKGROUND",
                            (0, 0),
                            (-1, 0),
                            colors.HexColor("#1e293b"),
                        ),
                        (
                            "TEXTCOLOR",
                            (0, 0),
                            (-1, 0),
                            colors.HexColor("#ffffff"),
                        ),
                        ("VALIGN", (0, 0), (-1, -1), "TOP"),
                        (
                            "GRID",
                            (0, 0),
                            (-1, -1),
                            0.5,
                            colors.HexColor("#cbd5e1"),
                        ),
                        ("TOPPADDING", (0, 0), (-1, -1), 4),
                        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                        ("LEFTPADDING", (0, 0), (-1, -1), 5),
                        ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                    ]
                    for r_i in range(1, len(parsed_rows)):
                        if r_i % 2 == 1:
                            t_style.append(
                                (
                                    "BACKGROUND",
                                    (0, r_i),
                                    (-1, r_i),
                                    colors.HexColor("#f8fafc"),
                                )
                            )
                        else:
                            t_style.append(
                                (
                                    "BACKGROUND",
                                    (0, r_i),
                                    (-1, r_i),
                                    colors.HexColor("#ffffff"),
                                )
                            )
                    t_md.setStyle(TableStyle(t_style))
                    flowables.append(Spacer(1, 4))
                    flowables.append(t_md)
                    flowables.append(Spacer(1, 6))
            continue

        # 5. Images: ![alt](url)
        img_match = re.match(r"^!\[(.*?)\]\((.*?)\)", line.strip())
        if img_match:
            alt_text = img_match.group(1)
            img_src = img_match.group(2).split()[0]  # strip optional title

            # Resolve image path
            img_path = None
            if img_src.startswith("/"):
                candidate = (
                    base_docs_dir / "public" / img_src.lstrip("/")
                )
                if candidate.exists():
                    img_path = candidate
            else:
                candidate = file_path.parent / img_src
                if candidate.exists():
                    img_path = candidate

            if img_path and img_path.exists():
                try:
                    from PIL import Image as PILImage

                    with PILImage.open(img_path) as pil_img:
                        orig_w, orig_h = pil_img.size
                        aspect = orig_h / max(1, orig_w)
                        target_w = min(max_width, orig_w)
                        target_h = target_w * aspect
                        if target_h > 320:
                            target_h = 320
                            target_w = target_h / aspect

                    flowables.append(Spacer(1, 6))
                    flowables.append(
                        Image(
                            str(img_path),
                            width=target_w,
                            height=target_h,
                        )
                    )
                    if alt_text:
                        flowables.append(
                            safe_paragraph(
                                f"<i>{html.escape(alt_text)}</i>",
                                styles["CoverMeta"],
                            )
                        )
                    flowables.append(Spacer(1, 6))
                except Exception:
                    if alt_text:
                        flowables.append(
                            safe_paragraph(
                                f"[Image: {alt_text}]", styles["Body"]
                            )
                        )
            else:
                if alt_text:
                    flowables.append(
                        safe_paragraph(
                            f"<b>[Figure: {alt_text}]</b>", styles["Body"]
                        )
                    )
            i += 1
            continue

        # 6. Headings (#, ##, ###, ####)
        if line.startswith("#"):
            h_match = re.match(r"^(#{1,6})\s+(.*)", line)
            if h_match:
                level = len(h_match.group(1))
                h_raw = h_match.group(2).strip()
                if level == 1:
                    flowables.append(Spacer(1, 10))
                    flowables.append(safe_paragraph(h_raw, styles["H1"]))
                    flowables.append(
                        HRFlowable(
                            width="100%",
                            thickness=1,
                            color=colors.HexColor("#0284c7"),
                            spaceBefore=2,
                            spaceAfter=6,
                        )
                    )
                elif level == 2:
                    flowables.append(Spacer(1, 6))
                    flowables.append(safe_paragraph(h_raw, styles["H2"]))
                elif level == 3:
                    flowables.append(safe_paragraph(h_raw, styles["H3"]))
                else:
                    flowables.append(
                        safe_paragraph(f"<b>{h_raw}</b>", styles["CalloutTitle"])
                    )
                i += 1
                continue

        # 7. Horizontal Rules (--- or ***)
        if re.match(r"^(-{3,}|\*{3,}|_{3,})$", line.strip()):
            flowables.append(Spacer(1, 4))
            flowables.append(
                HRFlowable(
                    width="100%",
                    thickness=0.5,
                    color=colors.HexColor("#cbd5e1"),
                    spaceBefore=2,
                    spaceAfter=4,
                )
            )
            i += 1
            continue

        # 8. Lists (- , * , 1. )
        list_match = re.match(r"^(\s*)([-*+]|\d+\.)\s+(.*)", line)
        if list_match:
            bullet_sym = "•" if list_match.group(2) in ("-", "*", "+") else list_match.group(2)
            item_raw = list_match.group(3).strip()
            flowables.append(
                safe_paragraph(
                    f"&nbsp;&nbsp;<b>{bullet_sym}</b>&nbsp; {item_raw}",
                    styles["Bullet"],
                )
            )
            i += 1
            continue

        # 9. HTML Blocks (like <div class="qs-tiles">, </div>)
        if line.strip().startswith("<") and line.strip().endswith(">"):
            # Strip pure structural HTML tags from markdown
            i += 1
            continue

        # 10. Normal Paragraph
        p_lines = [line.strip()]
        i += 1
        while (
            i < total_lines
            and lines[i].strip()
            and not lines[i].startswith("#")
            and not lines[i].strip().startswith("```")
            and not lines[i].strip().startswith(":::")
            and not (
                lines[i].strip().startswith("|")
                and lines[i].strip().endswith("|")
            )
            and not lines[i].strip().startswith("- ")
            and not lines[i].strip().startswith("* ")
        ):
            p_lines.append(lines[i].strip())
            i += 1

        p_raw = " ".join(p_lines).strip()
        if p_raw:
            flowables.append(safe_paragraph(p_raw, styles["Body"]))

    return flowables


def build_complete_pdf(output_pdf_path):
    base_dir = Path(
        "c:/Users/Sailesh/Documents/Qaulium AI/testing applications/Q_Studio_Final"
    )
    docs_dir = base_dir / "docs"

    styles = get_styles()
    printable_width = 8.5 * 72 - 80  # 612 - 80 = 532 pt

    # Ordered sections and their documents
    sections = [
        (
            "PART 1: PLATFORM OVERVIEW & ARCHITECTURE",
            [
                ("Overview", "index.md"),
                (
                    "What is Qaulium Studio?",
                    "guide/what-is-qstudio.md",
                ),
                ("Core Concepts", "guide/concepts.md"),
                ("Tour of the Interface", "guide/tour.md"),
                ("System Architecture", "architecture/overview.md"),
            ],
        ),
        (
            "PART 2: GETTING STARTED & DEVELOPER WORKFLOW",
            [
                (
                    "Installation & First Run",
                    "guide/getting-started.md",
                ),
                ("Your First Workflow: Grover", "tutorials/grover.md"),
                (
                    "Code-First: Python SDK & CLI",
                    "guide/code-first.md",
                ),
            ],
        ),
        (
            "PART 3: WORKFLOW BUILDING & CANVAS",
            [
                ("The Integration Canvas", "guide/canvas.md"),
                ("Circuit Composer", "guide/composer.md"),
                (
                    "Composite Blocks & Sub-Circuits",
                    "guide/composites.md",
                ),
                (
                    "Dynamic Circuits & Control Flow",
                    "guide/dynamic-circuits.md",
                ),
                ("Data Loader", "guide/data-loading.md"),
                ("Node Catalog Overview", "reference/nodes.md"),
            ],
        ),
        (
            "PART 4: INTERACTIVE NOTEBOOK & CODE VIEW",
            [
                (
                    "The Code View: Colab / Jupyter Reactive Environment",
                    "guide/code-view.md",
                ),
            ],
        ),
        (
            "PART 5: EXECUTION, BACKENDS & PARAMETER SWEEPS",
            [
                ("Run & Read Results", "guide/running.md"),
                ("Execution Backends & QPUs", "guide/backends.md"),
                (
                    "Preview, History, Compare & Debug",
                    "guide/history.md",
                ),
                ("Parameter Sweeps", "guide/sweeps.md"),
                (
                    "Batteries, Plans & Usage Perks",
                    "guide/batteries.md",
                ),
            ],
        ),
        (
            "PART 6: COMPILERS, VERIFICATION & BUILD FACTORY",
            [
                ("Circuit Compilers", "guide/compilers.md"),
                (
                    "Verification, Assertions & Compile Checks",
                    "guide/verify.md",
                ),
                ("Build Factory Engine", "architecture/build-factory.md"),
                (
                    "Compile & Execute Pipeline",
                    "architecture/compile-execute.md",
                ),
                ("IR Specification (qstudio-ir/v0.3)", "reference/ir.md"),
            ],
        ),
        (
            "PART 7: DEPLOYMENT, SHARING & HOSTING",
            [
                ("Deploy as an Instance", "guide/deploy.md"),
                ("HTTP API Usage", "guide/api-usage.md"),
                ("Sharing & Organization Accounts", "guide/sharing.md"),
                ("Self-Host the Platform", "guide/self-host.md"),
            ],
        ),
        (
            "PART 8: TUTORIALS & WORKED EXAMPLES",
            [
                ("Tutorial Showcase", "tutorials/index.md"),
                (
                    "Custom Oracles for Grover",
                    "tutorials/custom-oracle.md",
                ),
                (
                    "Classical-Quantum Bridge",
                    "tutorials/bridge.md",
                ),
                ("VQC to Grover Bridge", "tutorials/vqc-grover.md"),
                ("Quantum Machine Learning (QML)", "tutorials/qml.md"),
                ("Shor's Factoring (N=15)", "tutorials/shor.md"),
                (
                    "Composite Grouping Walkthrough",
                    "tutorials/composite.md",
                ),
                (
                    "Feed-Forward Dynamic Control",
                    "tutorials/feed-forward.md",
                ),
                (
                    "SDK Statistical Parity & Golden Conformance",
                    "tutorials/sdk-parity.md",
                ),
            ],
        ),
        (
            "PART 9: INTERACTIVE TOOLS & PLAYGROUND",
            [
                ("API Playground", "playground/index.md"),
                ("Circuit Lab (In-Browser)", "playground/circuits.md"),
                (
                    "Node & Port Compatibility Explorer",
                    "playground/nodes.md",
                ),
                ("Execution Cost Calculator", "playground/costs.md"),
            ],
        ),
        (
            "PART 10: COMPLETE TECHNICAL REFERENCE",
            [
                ("HTTP API Endpoints", "reference/api.md"),
                ("CLI Reference (qstudio)", "reference/cli.md"),
                (
                    "Graph JSON Format & Schema",
                    "reference/graph-format.md",
                ),
                ("Port Types & Rules", "reference/ports.md"),
                ("Backend Matrix", "reference/backends.md"),
                ("Classical Contract", "CLASSICAL_CONTRACT.md"),
                (
                    "Platform Configuration Options",
                    "reference/configuration.md",
                ),
                ("Keyboard & Mouse Controls", "reference/controls.md"),
                (
                    "Extending: Creating Custom Nodes",
                    "architecture/extending.md",
                ),
            ],
        ),
        (
            "PART 11: TROUBLESHOOTING, BENCHMARKS & SPECIFICATIONS",
            [
                (
                    "Common Problems & Troubleshooting",
                    "project/troubleshooting.md",
                ),
                ("Platform Limits & Known Gaps", "project/limits.md"),
                ("Development Status", "project/status.md"),
                ("System Benchmarks", "BENCHMARKS.md"),
                (
                    "Build Factory Benchmarks",
                    "build_factory_benchmarks.md",
                ),
                ("Scale & Load Test Report", "SCALE.md"),
                ("Security Threat Model", "THREAT_MODEL.md"),
                ("MENOS Engine Analysis", "menos_issues.md"),
                ("State of the Platform", "STATE_OF_THE_PLATFORM.md"),
                ("Phase 1.6 Implementation Plan", "PLAN_1_6.md"),
                ("Phase 1.7 Technical Roadmap", "PLAN_1_7.md"),
                ("Platform Audit & TLS Diagnostics", "AUDIT.md"),
                (
                    "Developer & Testing Guide",
                    "project/development.md",
                ),
                ("Architectural Design Notes", "project/notes.md"),
            ],
        ),
    ]

    story = []

    # ==================== COVER PAGE ====================
    story.append(Spacer(1, 40))
    # Brand Top Accent
    t_banner = Table(
        [
            [
                Paragraph(
                    "<b>QAULIUM AI · PLATFORM DOCUMENTATION</b>",
                    ParagraphStyle(
                        "Banner",
                        fontName="Helvetica-Bold",
                        fontSize=10,
                        leading=12,
                        textColor=colors.HexColor("#0284c7"),
                    ),
                )
            ]
        ],
        colWidths=[printable_width],
    )
    story.append(t_banner)
    story.append(Spacer(1, 16))

    story.append(Paragraph("QAULIUM STUDIO", styles["CoverTitle"]))
    story.append(
        Paragraph(
            "Complete Platform Architecture, Integration Canvas & Operational Reference Manual",
            styles["CoverSubtitle"],
        )
    )

    story.append(
        HRFlowable(
            width="100%",
            thickness=2,
            color=colors.HexColor("#0284c7"),
            spaceBefore=0,
            spaceAfter=20,
        )
    )

    # Executive Overview Box on Cover
    summary_text = (
        "<b>Qaulium Studio</b> is a comprehensive, production-grade visual workbench and "
        "interactive computing platform for end-to-end quantum-to-quantum and quantum-AI workflows. "
        "It features a <b>dual-mode development environment</b> uniting a drag-and-drop <b>Visual Flow Canvas</b> "
        "with an interactive <b>Google Colab / Jupyter-style Reactive Notebook (The Code View)</b>, "
        "complete with cell execution counts [n], stage-cached execution provenance, live multi-qubit Bloch spheres, "
        "interactive shot-replay histograms, parameter tuning sliders ('Interact'), and bidirectional graph synchronization."
    )
    t_box = Table(
        [[Paragraph(summary_text, styles["Body"])]],
        colWidths=[printable_width],
    )
    t_box.setStyle(
        TableStyle(
            [
                (
                    "BACKGROUND",
                    (0, 0),
                    (-1, -1),
                    colors.HexColor("#f8fafc"),
                ),
                (
                    "BOX",
                    (0, 0),
                    (-1, -1),
                    1,
                    colors.HexColor("#cbd5e1"),
                ),
                (
                    "LINELEFT",
                    (0, 0),
                    (0, -1),
                    4,
                    colors.HexColor("#0284c7"),
                ),
                ("LEFTPADDING", (0, 0), (-1, -1), 16),
                ("RIGHTPADDING", (0, 0), (-1, -1), 16),
                ("TOPPADDING", (0, 0), (-1, -1), 12),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 12),
            ]
        )
    )
    story.append(t_box)
    story.append(Spacer(1, 30))

    # Core Features Summary Grid
    features_data = [
        [
            Paragraph(
                "<b>Interactive Notebook</b>", styles["CalloutTitle"]
            ),
            Paragraph(
                "<b>Visual Integration Canvas</b>", styles["CalloutTitle"]
            ),
        ],
        [
            Paragraph(
                "Jupyter/Colab-style reactive cells, per-cell run [n], 3D Bloch spheres, live histograms, Interact sliders.",
                styles["TableCell"],
            ),
            Paragraph(
                "Typed ports (qubits, unitaries, parameters, counts), automatic cycle detection, composites, dynamic circuits.",
                styles["TableCell"],
            ),
        ],
        [
            Paragraph(
                "<b>Deterministic Build Factory</b>",
                styles["CalloutTitle"],
            ),
            Paragraph(
                "<b>Universal Hybrid Backends</b>",
                styles["CalloutTitle"],
            ),
        ],
        [
            Paragraph(
                "Deterministic DAG to qstudio-ir/v0.3 compilation, content-addressed stage caching, verification assertions.",
                styles["TableCell"],
            ),
            Paragraph(
                "Seamless execution across Qiskit Aer (statevector/shots/noisy), PennyLane (default/lightning), and IBM Quantum QPUs.",
                styles["TableCell"],
            ),
        ],
    ]
    t_feat = Table(features_data, colWidths=[printable_width / 2] * 2)
    t_feat.setStyle(
        TableStyle(
            [
                (
                    "BACKGROUND",
                    (0, 0),
                    (-1, -1),
                    colors.HexColor("#f1f5f9"),
                ),
                (
                    "GRID",
                    (0, 0),
                    (-1, -1),
                    0.5,
                    colors.HexColor("#cbd5e1"),
                ),
                ("TOPPADDING", (0, 0), (-1, -1), 6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                ("LEFTPADDING", (0, 0), (-1, -1), 10),
                ("RIGHTPADDING", (0, 0), (-1, -1), 10),
            ]
        )
    )
    story.append(t_feat)
    story.append(Spacer(1, 50))

    # Document Metadata Block
    meta_text = (
        "<b>Platform Release:</b> Phase 1.6 / Channel 1 (Integration Canvas)<br/>"
        "<b>Supported SDKs:</b> Qiskit 2.5.2 · PennyLane 0.45.1 · Qiskit Aer 0.18.0 · IBM Quantum Runtime 0.50.0<br/>"
        "<b>Compiled Specifications:</b> Complete 65-document repository coverage<br/>"
        "<b>Published by:</b> Qaulium AI Architecture & Engineering Team"
    )
    story.append(Paragraph(meta_text, styles["CoverMeta"]))
    story.append(PageBreak())

    # ==================== TABLE OF CONTENTS ====================
    story.append(Paragraph("Table of Contents", styles["H1"]))
    story.append(
        HRFlowable(
            width="100%",
            thickness=1,
            color=colors.HexColor("#0284c7"),
            spaceBefore=2,
            spaceAfter=12,
        )
    )

    for part_title, docs in sections:
        story.append(Paragraph(part_title, styles["TOCPart"]))
        for doc_title, doc_rel in docs:
            story.append(
                Paragraph(
                    f"&nbsp;&nbsp;&nbsp;&nbsp;• <b>{doc_title}</b> <font color='#64748b' size='7.5'>({doc_rel})</font>",
                    styles["TOCItem"],
                )
            )
        story.append(Spacer(1, 4))

    story.append(PageBreak())

    # ==================== DOCUMENT SECTIONS ====================
    doc_counter = 0
    for part_idx, (part_title, docs) in enumerate(sections, 1):
        # Section Header Banner
        banner_table = Table(
            [[Paragraph(f"<b>{part_title}</b>", styles["PartBanner"])]],
            colWidths=[printable_width],
        )
        banner_table.setStyle(
            TableStyle(
                [
                    (
                        "BACKGROUND",
                        (0, 0),
                        (-1, -1),
                        colors.HexColor("#0f172a"),
                    ),
                    ("TOPPADDING", (0, 0), (-1, -1), 14),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 14),
                    ("LEFTPADDING", (0, 0), (-1, -1), 14),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 14),
                ]
            )
        )
        story.append(banner_table)
        story.append(Spacer(1, 16))

        for doc_title, doc_rel in docs:
            doc_counter += 1
            file_path = docs_dir / doc_rel
            if not file_path.exists():
                print(f"Warning: File {file_path} not found!")
                continue

            content = file_path.read_text(encoding="utf-8")
            flowables = parse_markdown_to_flowables(
                content, file_path, docs_dir, styles, max_width=printable_width
            )

            # Document boundary header
            header_bar = Paragraph(
                f"<font color='#0284c7' size='8'><b>DOCUMENT {doc_counter} · {doc_rel}</b></font>",
                styles["CalloutTitle"],
            )
            story.append(header_bar)
            story.extend(flowables)
            story.append(Spacer(1, 14))
            story.append(
                HRFlowable(
                    width="100%",
                    thickness=0.5,
                    color=colors.HexColor("#e2e8f0"),
                    spaceBefore=4,
                    spaceAfter=14,
                )
            )

        story.append(PageBreak())

    print(
        f"Building PDF with {len(story)} story flowables across {doc_counter} documents..."
    )
    doc = SimpleDocTemplate(
        str(output_pdf_path),
        pagesize=letter,
        leftMargin=40,
        rightMargin=40,
        topMargin=42,
        bottomMargin=42,
    )
    doc.build(story, canvasmaker=NumberedCanvas)
    print(f"PDF successfully built at: {output_pdf_path}")


if __name__ == "__main__":
    # Not the old design PDF at the repository root (Quantum_AI_Studio_Complete_Documentation.pdf): that file is
    # a legacy document kept as it was, under the product's former working name (docs/release/NAMING.md).
    out_path = Path("Qaulium_Studio_Complete_Documentation.pdf")
    build_complete_pdf(out_path)
