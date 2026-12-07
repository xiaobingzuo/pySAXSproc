"""The Word report of a batch run (bioSAXSmatV4 wrote it through ActiveX Word).

Built with python-docx: title page with folders, time and outlier settings,
a summary table (one row per serial: shots, outliers, background, Rg, I(0),
Dmax, damage), then one section per serial with its text and figures, each
starting on a new page.

python-docx writes ``.docx``.  When the chosen name ends in ``.doc`` (the
default ``myReport.doc``, as in MATLAB), Microsoft Word is asked -- through
COM, Windows only -- to save it in the old Word 97–2003 format; when Word is
not available the report is kept as ``.docx`` next to it and the caller is
told so through the returned path.

**An existing report is never overwritten**: the new run is appended to it,
after a page break, under its own title with the date and time.  A ``.docx``
is extended with python-docx; a ``.doc`` by Word (the new part is built as a
temporary ``.docx`` and inserted at the end with ``Range.InsertFile``).  The
existing file is never touched when it cannot be patched; instead:

* ``.docx`` open in Word / unreadable -> new file ``<name>_<date>_<time>.docx``;
* ``.doc`` open in Word, or Word not available -> ``<name>.docx`` beside it
  (created, or appended to if an earlier run already fell back to it).

``run.report_note`` says what happened.
"""

from __future__ import annotations

import datetime as _dt
import os
import tempfile

from docx import Document
from docx.enum.text import WD_BREAK
from docx.shared import Inches, Pt, RGBColor


FIGURE_WIDTH_IN = 6.5
WD_FORMAT_DOCUMENT97 = 0
WD_PAGE_BREAK = 7
WD_COLLAPSE_END = 0
COLOURS = {"warn": RGBColor(0xC8, 0x64, 0x00), "error": RGBColor(0xC8, 0x28, 0x1E)}


def _paragraph(document, text: str, level: str = "ok", bold: bool = False) -> None:
    run = document.add_paragraph().add_run(text)
    run.bold = bold
    if level in COLOURS:
        run.font.color.rgb = COLOURS[level]


def _cell(value) -> str:
    return "" if value is None else str(value)


def new_document():
    document = Document()
    for section in document.sections:
        section.top_margin = section.bottom_margin = Inches(0.6)
        section.left_margin = section.right_margin = Inches(0.8)
    document.styles["Normal"].font.size = Pt(10)
    return document


def build_document(run, document=None):
    """The report of ``run``; appended to ``document`` (after a page break) when given."""
    from .pipeline import summary_row

    settings = run.settings
    if document is None:
        document = new_document()
    else:
        document.add_paragraph().add_run().add_break(WD_BREAK.PAGE)

    document.add_heading(f"SAXS Batch Processing Report — {run.started:%Y-%m-%d %H:%M}", level=0)
    params = settings.outliers
    lines = [
        f"Time: {run.started:%Y-%m-%d %H:%M:%S}",
        f"SAXS 1-D data: {settings.saxs_dir}",
        f"WAXS 1-D data: {settings.waxs_dir if settings.process_waxs else '(not processed)'}",
        f"Results: {settings.processed_dir}",
        f"Serial1 sequence: {settings.serials}  →  {', '.join(map(str, run.order))}",
        f"Outlier test: {params.describe()}",
        "WAXS outliers: " + ("own test" if settings.waxs_own_outliers else "the SAXS outlier shots"),
        f"Background subtraction: I_sub = I_sample − {settings.alpha:g}·I_background − {settings.beta:g}; "
        "a name containing 'buf' or 'bkg' is the background for the following samples",
        "Analysis: " + (", ".join(x for x, on in (("Guinier (ATSAS autorg)", settings.guinier),
                                                 (f"P(r) (ATSAS datgnom; q from autorg's q_min to "
                                                  f"{settings.pddf_q_max:g} Å⁻¹)", settings.pddf)) if on)
                        or "none")
        + (f"  [ATSAS: {settings.atsas_bin}]" if settings.guinier or settings.pddf else ""),
    ]
    if run.stopped:
        lines.append("The run was stopped before the end of the sequence.")
    for line in lines:
        document.add_paragraph(line)

    document.add_heading("Summary", level=1)
    columns = ["Serial", "Name", "Type", "Shots", "Outliers", "Background", "Rg (Å)", "I(0)",
               "Dmax (Å)", "Damage"]
    table = document.add_table(rows=1, cols=len(columns))
    table.style = "Light Grid Accent 1"
    for cell, title in zip(table.rows[0].cells, columns):
        cell.text = title
    for result in run.results:
        row = summary_row(result)
        rg = f"{row[6]} ± {row[7]}" if row[6] else ""
        damage = result.damage.verdict.split(";")[0] if result.damage else ""
        values = [row[0], row[1], row[2], row[3], row[4], row[5], rg, row[8], row[11], damage]
        cells = table.add_row().cells
        for cell, value in zip(cells, values):
            cell.text = _cell(value)
    for row in table.rows:
        for cell in row.cells:
            for paragraph in cell.paragraphs:
                for text_run in paragraph.runs:
                    text_run.font.size = Pt(8)

    for result in run.results:
        document.add_paragraph().add_run().add_break(WD_BREAK.PAGE)
        document.add_heading(f"Serial {result.serial1}: {result.name}", level=1)
        if result.role == "background":
            _paragraph(document, "This is a BACKGROUND data set; it is subtracted from the following samples.",
                       bold=True)
        elif result.role == "sample":
            _paragraph(document, "This is a SAMPLE data set"
                       + (f"; background: {result.background}." if result.background else
                          "; no background before it, not subtracted."), bold=True)
        for detector in (result.saxs, result.waxs):
            if detector is None:
                continue
            document.add_paragraph(
                f"{detector.group.name}: total {detector.n_shots} scans "
                f"(serial2 {' '.join(map(str, detector.serial2))}); outliers: "
                f"{' '.join(map(str, detector.outliers)) or 'none'}"
                + (f" (severe: {' '.join(map(str, detector.severe)) or 'none'}; minor: "
                   f"{' '.join(map(str, detector.minor)) or 'none'})" if detector.outliers else "") + "."
                + (f"  Averaged: {os.path.basename(detector.avg_path)}" if detector.avg_path else "")
                + (f"; subtracted: {os.path.basename(detector.bsub_path)}" if detector.bsub_path else ""))
        if result.damage is not None:
            _paragraph(document, "Radiation damage check: " + result.damage.verdict,
                       "warn" if result.damage.severity else "ok")
        if result.guinier is not None:
            g = result.guinier
            document.add_paragraph(f"Guinier: Rg = {g.rg:.3f} ± {g.rg_err:.3f} Å;  I(0) = {g.i0:.3e} ± "
                                   f"{g.i0_err:.2e};  fitting quality {round(100 * g.quality)}%;  "
                                   f"aggregated (if < 0): {g.aggregation:.2f}")
        if result.gnom is not None:
            p = result.gnom
            q_range = (f";  q {p.fit[0, 0]:.4f}–{p.fit[-1, 0]:.4f} Å⁻¹" if len(p.fit) else "")
            document.add_paragraph(f"P(r): Dmax = {p.dmax:.1f} Å;  Rg = {p.rg:.3f} ± {p.rg_err:.3f} Å;  "
                                   f"I(0) = {p.i0:.3e};  GNOM total estimate {p.total_estimate:.2f} ({p.quality})"
                                   + q_range)
        for level, text in result.messages:
            if level in COLOURS:
                _paragraph(document, text, level)
        for caption, path in result.figures:
            if os.path.isfile(path):
                document.add_paragraph(caption).runs[0].italic = True
                document.add_picture(path, width=Inches(FIGURE_WIDTH_IN))
    return document


def _to_doc(docx_path: str, doc_path: str) -> None:
    """Have Word save ``docx_path`` as a Word 97–2003 ``.doc``."""
    import pythoncom
    import win32com.client

    pythoncom.CoInitialize()
    word = None
    try:
        word = win32com.client.DispatchEx("Word.Application")
        word.Visible = False
        word.DisplayAlerts = 0
        document = word.Documents.Open(os.path.abspath(docx_path), ReadOnly=True)
        try:
            document.SaveAs2(os.path.abspath(doc_path), FileFormat=WD_FORMAT_DOCUMENT97)
        finally:
            document.Close(False)
    finally:
        if word is not None:
            word.Quit()
        pythoncom.CoUninitialize()


def _append_to_doc(doc_path: str, part_docx: str) -> None:
    """Have Word append ``part_docx`` to the existing ``doc_path`` (page break first) and save."""
    import pythoncom
    import win32com.client

    pythoncom.CoInitialize()
    word = None
    try:
        word = win32com.client.DispatchEx("Word.Application")
        word.Visible = False
        word.DisplayAlerts = 0
        document = word.Documents.Open(os.path.abspath(doc_path), ReadOnly=False, AddToRecentFiles=False)
        try:
            if document.ReadOnly:        # e.g. open in another Word window
                raise PermissionError(f"{doc_path} is open elsewhere")
            end = document.Content
            end.Collapse(WD_COLLAPSE_END)
            end.InsertBreak(WD_PAGE_BREAK)
            end = document.Content
            end.Collapse(WD_COLLAPSE_END)
            end.InsertFile(os.path.abspath(part_docx))
            document.Save()
        finally:
            document.Close(False)
    finally:
        if word is not None:
            word.Quit()
        pythoncom.CoUninitialize()


def _stamped(path: str, started: _dt.datetime) -> str:
    base = os.path.splitext(path)[0]
    return f"{base}_{started:%Y%m%d_%H%M%S}.docx"


def _save_docx(run, path: str) -> str:
    """Create ``path`` or append to it; returns the path written (time-stamped on failure)."""
    if os.path.exists(path):
        try:
            document = build_document(run, Document(path))
            document.save(path)
            run.report_note = f"appended to the existing report {os.path.basename(path)}"
            return path
        except Exception as exc:     # open in Word, not a .docx ...
            fallback = _stamped(path, run.started)
            build_document(run).save(fallback)
            run.report_note = (f"could not add to {os.path.basename(path)} ({type(exc).__name__}: {exc}); "
                               f"written to {os.path.basename(fallback)} instead")
            return fallback
    build_document(run).save(path)
    run.report_note = f"new report {os.path.basename(path)}"
    return path


def write_report(run) -> str:
    """Write the report -- appending to an existing one; returns the path written
    and sets ``run.report_note`` (what happened, for the messages)."""
    name = run.settings.report_name.strip() or "myReport.doc"
    if not os.path.splitext(name)[1]:
        name += ".doc"
    path = name if os.path.isabs(name) else os.path.join(run.settings.processed_dir, name)
    if not path.lower().endswith(".doc"):
        return _save_docx(run, path)

    if os.path.exists(path):
        # Existing .doc: Word inserts the new part at its end.
        handle, part = tempfile.mkstemp(suffix=".docx")
        os.close(handle)
        try:
            build_document(run).save(part)
            _append_to_doc(path, part)
            run.report_note = f"appended to the existing report {os.path.basename(path)}"
            return path
        except Exception as exc:     # no Word, file open, damaged file: never overwrite it
            written = _save_docx(run, path + "x")
            run.report_note = (f"could not add to {os.path.basename(path)} ({type(exc).__name__}); "
                               + run.report_note)
            return written
        finally:
            try:
                os.remove(part)
            except OSError:
                pass

    docx_path = path + "x"
    if os.path.exists(docx_path):
        # An earlier run fell back to .docx: keep adding to that one.
        written = _save_docx(run, docx_path)
        run.report_note += " (Word was not available for .doc earlier)"
        return written
    build_document(run).save(docx_path)
    try:
        _to_doc(docx_path, path)
    except Exception:            # no Word / not Windows: keep the .docx
        run.report_note = f"Microsoft Word not available: new report {os.path.basename(docx_path)}"
        return docx_path
    try:
        os.remove(docx_path)
    except OSError:
        pass
    run.report_note = f"new report {os.path.basename(path)}"
    return path

