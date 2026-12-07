import os, subprocess, tempfile, shutil, uuid, io, re
from flask import Flask, request, send_file, jsonify, send_from_directory
from werkzeug.utils import secure_filename

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 30 * 1024 * 1024
LO_LOCK = "/tmp/tahwela_lo"

ERR = {
 "nofile": ("اختر ملفاً أولاً", "Please choose a file first"),
 "badtype": ("نوع الملف غير مناسب لهذه الأداة", "This file type does not fit this tool"),
 "fail": ("تعذّر تحويل هذا الملف", "Could not convert this file"),
 "notables": ("لم أجد جداول في هذا الملف. قد يكون ممسوحاً ضوئياً (صورة)", "No tables found. The PDF may be a scan (image)"),
 "ocrempty": ("لم أستطع قراءة أي نص في هذا الملف. جرّب صورة أوضح", "No readable text found. Try a clearer scan or photo"),
 "toomany": ("الملف الممسوح أكثر من 12 صفحة. قسّمه إلى أجزاء أصغر", "Scanned file has more than 12 pages. Please split it"),
 "scan": ("هذا الملف ممسوح ضوئياً (صور) ولا يحتوي نصاً، لا يمكن تحويله بدقة", "This PDF looks scanned (images only, no text); it cannot be converted accurately"),
}
def err(code, status=400):
    return jsonify(error=code, ar=ERR[code][0], en=ERR[code][1]), status

def lo_convert(src, outdir, fmt):
    prof = tempfile.mkdtemp(prefix="lo_prof_")
    try:
        subprocess.run(["soffice", f"-env:UserInstallation=file://{prof}", "--headless",
            "--convert-to", fmt, "--outdir", outdir, src],
            check=True, timeout=120, capture_output=True)
    finally:
        shutil.rmtree(prof, ignore_errors=True)

def pdf_has_text(path):
    import pymupdf
    d = pymupdf.open(path)
    n = sum(len(p.get_text().strip()) for p in d)
    return n > 20

OCR_MAX_PAGES = 12
OCR_LOCK = "/tmp/tahwela_ocr.lock"
ARABIC_RE = re.compile(r"[\u0600-\u06FF]")
LATIN_RE = re.compile(r"[A-Za-z]")

def ocr_pages(src):
    """Yield (page_no, png_path) one page at a time to keep RAM low."""
    import pymupdf
    from PIL import Image, ImageOps
    d = os.path.dirname(src)
    ext = src.rsplit(".", 1)[-1].lower()
    if ext == "pdf":
        doc = pymupdf.open(src)
        if len(doc) > OCR_MAX_PAGES: raise ValueError("toomany")
        for i, page in enumerate(doc, 1):
            pix = page.get_pixmap(dpi=200, colorspace=pymupdf.csGRAY)
            p = os.path.join(d, f"pg{i}.png"); pix.save(p); del pix
            yield i, p
            os.remove(p)
    else:
        im = ImageOps.exif_transpose(Image.open(src)).convert("L")
        if max(im.size) > 3000: im.thumbnail((3000, 3000))
        p = os.path.join(d, "pg1.png"); im.save(p); del im
        yield 1, p

def run_tess(png, tsv=False):
    import fcntl
    env = dict(os.environ, OMP_THREAD_LIMIT="1")
    args = ["tesseract", png, "stdout", "-l", "ara+eng", "--psm", "3"] + (["tsv"] if tsv else [])
    with open(OCR_LOCK, "w") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)   # one OCR at a time (512 MB RAM)
        r = subprocess.run(args, capture_output=True, timeout=240, env=env)
    return r.stdout.decode("utf-8", "replace")

def set_rtl(p):
    from docx.oxml import OxmlElement
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    pPr = p._p.get_or_add_pPr(); pPr.append(OxmlElement("w:bidi"))
    p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    for r in p.runs:
        rPr = r._r.get_or_add_rPr(); rPr.append(OxmlElement("w:rtl"))

def ocr_to_docx(src, out):
    import docx
    from docx.shared import Pt
    D = docx.Document(); total = 0
    D.styles["Normal"].font.name = "Arial"; D.styles["Normal"].font.size = Pt(12)
    for i, png in ocr_pages(src):
        txt = run_tess(png)
        if i > 1: D.add_page_break()
        for para in re.split(r"\n\s*\n", txt):
            para = " ".join(l.strip() for l in para.splitlines() if l.strip())
            if not para: continue
            total += len(para)
            p = D.add_paragraph(para)
            if len(ARABIC_RE.findall(para)) > len(LATIN_RE.findall(para)): set_rtl(p)
    if total < 5: raise ValueError("ocrempty")
    D.save(out)

def ocr_to_xlsx(src, out):
    import openpyxl, csv
    wb = openpyxl.Workbook(); wb.remove(wb.active); total = 0
    for i, png in ocr_pages(src):
        rows = {}
        for r in csv.DictReader(io.StringIO(run_tess(png, tsv=True)), delimiter="\t", quoting=csv.QUOTE_NONE):
            t = (r.get("text") or "").strip()
            if not t or float(r.get("conf") or -1) < 0: continue
            key = (r["block_num"], r["par_num"], r["line_num"])
            rows.setdefault(key, []).append((int(r["left"]), int(r["width"]), int(r["height"]), t))
        ws = wb.create_sheet(f"Page {i}")
        allw = [w for ln in rows.values() for w in ln]
        if not allw: continue
        hs = sorted(w[2] for w in allw); g = 0.3 * hs[len(hs) // 2]
        wl = sorted(len(ln) for ln in rows.values()); prose = wl[len(wl) // 2] > 5
        cols = []
        for l, wd, _, _ in sorted(allw):
            if cols and (prose or l - cols[-1][1] <= g): cols[-1][1] = max(cols[-1][1], l + wd)
            else: cols.append([l, l + wd])
        for ln in rows.values():
            cells = [""] * len(cols)
            for l, wd, _, t in sorted(ln):
                k = next((n for n, c in enumerate(cols) if l < c[1] + 1), len(cols) - 1)
                cells[k] = (cells[k] + " " + t).strip()
            vals = []
            for c in cells:
                v = c.replace(",", "")
                vals.append(float(v) if re.fullmatch(r"-?\d+\.\d+", v) else int(v) if re.fullmatch(r"-?\d+", v) else c)
            total += sum(len(c) for c in cells); ws.append(vals)
    if not total: raise ValueError("ocrempty")
    wb.save(out)

def do_pdf2word(src, out):
    if not pdf_has_text(src): return ocr_to_docx(src, out)
    from pdf2docx import Converter
    cv = Converter(src); cv.convert(out); cv.close()

def do_word2pdf(src, out):
    d = os.path.dirname(out); lo_convert(src, d, "pdf")
    gen = os.path.join(d, os.path.splitext(os.path.basename(src))[0] + ".pdf")
    shutil.move(gen, out)

def do_pdf2excel(src, out):
    import pdfplumber, openpyxl
    if not pdf_has_text(src): return ocr_to_xlsx(src, out)
    wb = openpyxl.Workbook(); wb.remove(wb.active); count = 0
    with pdfplumber.open(src) as pdf:
        for i, page in enumerate(pdf.pages, 1):
            for j, t in enumerate(page.extract_tables(), 1):
                if not t: continue
                count += 1
                ws = wb.create_sheet(f"P{i}-T{j}"[:31])
                for row in t:
                    ws.append([(c or "").strip() if isinstance(c, str) or c is None else c for c in row])
                for r in ws.iter_rows():
                    for c in r:
                        if isinstance(c.value, str):
                            v = c.value.replace(",", "")
                            if re.fullmatch(r"-?\d+(\.\d+)?", v): c.value = float(v) if "." in v else int(v)
    if not count: raise ValueError("notables")
    wb.save(out)

def do_excel2pdf(src, out):
    do_word2pdf(src, out)

def do_compress(src, out):
    ext = src.rsplit(".", 1)[-1].lower()
    if ext == "pdf":
        subprocess.run(["gs", "-sDEVICE=pdfwrite", "-dCompatibilityLevel=1.4", "-dPDFSETTINGS=/ebook",
            "-dNOPAUSE", "-dQUIET", "-dBATCH", f"-sOutputFile={out}", src], check=True, timeout=120)
        if os.path.getsize(out) >= os.path.getsize(src):
            shutil.copy(src, out)
    else:
        from PIL import Image
        im = Image.open(src)
        if max(im.size) > 2000: im.thumbnail((2000, 2000))
        if ext == "png":
            im.save(out, optimize=True)
            if os.path.getsize(out) >= os.path.getsize(src): shutil.copy(src, out)
        else:
            im.convert("RGB").save(out, "JPEG", quality=70, optimize=True)
            if os.path.getsize(out) >= os.path.getsize(src): shutil.copy(src, out)

TOOLS = {
 "pdf-to-word":  (["pdf"], "docx", do_pdf2word),
 "word-to-pdf":  (["docx", "doc"], "pdf", do_word2pdf),
 "pdf-to-excel": (["pdf"], "xlsx", do_pdf2excel),
 "excel-to-pdf": (["xlsx", "xls"], "pdf", do_excel2pdf),
 "image-to-word": (["jpg", "jpeg", "png"], "docx", ocr_to_docx),
 "image-to-excel": (["jpg", "jpeg", "png"], "xlsx", ocr_to_xlsx),
 "compress":     (["pdf", "jpg", "jpeg", "png"], None, do_compress),
}
MIME = {"pdf":"application/pdf","docx":"application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "xlsx":"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet","jpg":"image/jpeg","jpeg":"image/jpeg","png":"image/png"}

@app.post("/api/convert/<tool>")
def convert(tool):
    if tool not in TOOLS: return err("fail", 404)
    f = request.files.get("file")
    if not f or not f.filename: return err("nofile")
    exts, outext, fn = TOOLS[tool]
    name = secure_filename(f.filename) or "file"
    ext = f.filename.rsplit(".", 1)[-1].lower() if "." in f.filename else ""
    if ext not in exts: return err("badtype")
    wd = tempfile.mkdtemp(prefix="tw_")
    try:
        src = os.path.join(wd, "in_" + uuid.uuid4().hex[:6] + "." + ext)
        f.save(src)
        oe = outext or ext
        out = os.path.join(wd, "out." + oe)
        try:
            fn(src, out)
        except ValueError as e:
            return err(str(e) if str(e) in ERR else "fail", 422)
        except Exception:
            app.logger.exception("convert failed")
            return err("fail", 500)
        if not os.path.exists(out): return err("fail", 500)
        base = os.path.splitext(name)[0] or "file"
        dl = base + ("-compressed." if tool == "compress" else ".") + oe
        data = io.BytesIO(open(out, "rb").read())
        resp = send_file(data, mimetype=MIME[oe], as_attachment=True, download_name=dl)
        resp.headers["X-Orig-Size"] = str(os.path.getsize(src))
        resp.headers["X-New-Size"] = str(os.path.getsize(out))
        resp.headers["Access-Control-Expose-Headers"] = "X-Orig-Size, X-New-Size, Content-Disposition"
        return resp
    finally:
        shutil.rmtree(wd, ignore_errors=True)

@app.errorhandler(413)
def big(e):
    return jsonify(error="big", ar="الملف أكبر من 30 ميجا", en="File is larger than 30 MB"), 413

@app.get("/")
def index(): return send_file("index.html")

@app.get("/healthz")
def hz(): return "ok"

if __name__ == "__main__":
    app.run("0.0.0.0", int(os.environ.get("PORT", 8080)))

@app.post("/debug/ocr")
def dbg():
    f = request.files["file"]; p = "/tmp/dbg_" + uuid.uuid4().hex[:5] + ".jpg"; f.save(p)
    res = {"ver": subprocess.run(["tesseract", "--version"], capture_output=True).stderr.decode()[:200] + subprocess.run(["tesseract", "--version"], capture_output=True).stdout.decode()[:200],
           "langs": subprocess.run(["tesseract", "--list-langs"], capture_output=True).stdout.decode()}
    from PIL import Image
    q = p + ".png"; Image.open(p).convert("L").save(q, dpi=(200, 200))
    for name, f, extra in [("jpg_psm3", p, ["--psm", "3"]), ("png_psm3", q, ["--psm", "3"]), ("png_psm6", q, ["--psm", "6"]), ("png_psm4", q, ["--psm", "4"]), ("png_psm11", q, ["--psm", "11"]), ("png_psm3_nodawg", q, ["--psm", "3", "-c", "load_system_dawg=0", "-c", "load_freq_dawg=0"]), ("best", q, ["--psm", "3", "--tessdata-dir", "/opt/best"]), ("orig", q, ["--psm", "3", "--tessdata-dir", "/opt/orig"]), ("orig_oem0", q, ["--psm", "3", "--oem", "0", "--tessdata-dir", "/opt/orig"])]:
        r = subprocess.run(["tesseract", f, "stdout", "-l", "ara"] + extra, capture_output=True, timeout=120)
        res[name] = [r.returncode, r.stdout.decode()[:120], r.stderr.decode()[:120]]
    os.remove(p); return jsonify(res)
