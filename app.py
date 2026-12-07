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

def do_pdf2word(src, out):
    if not pdf_has_text(src): raise ValueError("scan")
    from pdf2docx import Converter
    cv = Converter(src); cv.convert(out); cv.close()

def do_word2pdf(src, out):
    d = os.path.dirname(out); lo_convert(src, d, "pdf")
    gen = os.path.join(d, os.path.splitext(os.path.basename(src))[0] + ".pdf")
    shutil.move(gen, out)

def do_pdf2excel(src, out):
    import pdfplumber, openpyxl
    if not pdf_has_text(src): raise ValueError("scan")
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
