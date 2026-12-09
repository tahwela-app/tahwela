import os, tempfile, json, subprocess, shutil, uuid, io, re, time
from flask import Flask, request, send_file, jsonify, send_from_directory, session
from werkzeug.utils import secure_filename

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 30 * 1024 * 1024
app.secret_key = os.environ.get("SECRET_KEY") or os.urandom(32)
LO_LOCK = "/tmp/tahwela_lo"

try:
    import db as dbm
    dbm.init()
except Exception:
    app.logger.exception("accounts db unavailable")
    dbm = None

ERR = {
 "nofile": ("اختر ملفاً أولاً", "Please choose a file first"),
 "badtype": ("نوع الملف غير مناسب لهذه الأداة", "This file type does not fit this tool"),
 "fail": ("تعذّر تحويل هذا الملف", "Could not convert this file"),
 "notables": ("لم أجد جداول في هذا الملف. قد يكون ممسوحاً ضوئياً (صورة)", "No tables found. The PDF may be a scan (image)"),
 "ocrempty": ("لم أستطع قراءة أي نص في هذا الملف. جرّب صورة أوضح", "No readable text found. Try a clearer scan or photo"),
 "toomany": ("الملف الممسوح أكثر من 5 صفحات. قسّمه إلى أجزاء أصغر", "Scanned file has more than 5 pages. Please split it"),
 "range": ("أرقام الصفحات غير صحيحة. مثال: من 2 إلى 5", "Invalid page range. Example: from 2 to 5"),
 "need2": ("اختر ملفين PDF على الأقل", "Choose at least two PDF files"),
 "toomany40": ("الملف أكثر من 40 صفحة. قسّمه أولاً", "More than 40 pages. Please split it first"),
 "quota3d": ("وصلنا للحد المجاني اليومي لخدمة 3D. جرّب لاحقاً (بعد ساعات)", "The free daily 3D quota is used up. Please try again in a few hours"),
 "fail3d": ("خدمة 3D المجانية مشغولة أو لم تقرأ الصورة. جرّب صورة أوضح لجسم واحد", "The free 3D service is busy or could not read the image. Try a clearer photo of one object"),
 "cadfail": ("تعذّر قراءة ملف الرسم. قد يكون الملف تالفاً أو الصيغة غير مدعومة", "Could not read this drawing. The file may be damaged or the format unsupported"),
 "kmlrange": ("KML يتطلب إحداثيات خطوط طول وعرض بالدرجات (WGS84). إحداثيات هذا الرسم ليست درجات جغرافية، لذا استخدم Shapefile أو GDB أو GeoPackage بدلاً منه", "KML needs lon/lat degrees (WGS84). This drawing's coordinates are not geographic degrees, so use Shapefile, GDB or GeoPackage instead"),
 "cadcomplex": ("الرسمة أكبر أو أعقد من طاقة الخطة المجانية. جرّب ملفاً أصغر أو قسّم الرسمة لأجزاء", "This drawing is too large or complex for the free plan. Try a smaller file or split the drawing"),
 "cadempty": ("لم أجد عناصر رسم قابلة للتحويل في الملف", "No convertible drawing elements were found in this file"),
 "cadbig": ("الملف كبير على الاستضافة المجانية (IFC حتى 15 ميجا، ورسومات حتى 300 ألف عنصر)", "File is too large for the free host (IFC up to 15 MB, drawings up to 300k elements)"),
 "big": ("البيانات أكبر من الحد المسموح", "Data is larger than the allowed limit"),
 "scan": ("هذا الملف ممسوح ضوئياً (صور) ولا يحتوي نصاً، لا يمكن تحويله بدقة", "This PDF looks scanned (images only, no text); it cannot be converted accurately"),
 "nodb": ("الحسابات غير متاحة حالياً (قاعدة البيانات غير مفعّلة)", "Accounts are unavailable right now (database not enabled)"),
 "bad": ("البريد الإلكتروني غير صحيح", "Invalid email address"),
 "short": ("كلمة السر يجب أن تكون 8 أحرف على الأقل", "Password must be at least 8 characters"),
 "taken": ("هذا البريد مسجل بالفعل. جرّب تسجيل الدخول", "This email is already registered. Try logging in"),
 "wrong": ("البريد أو كلمة السر غير صحيحة", "Wrong email or password"),
 "full": ("وصلت لحد السير المحفوظة (10). احذف واحدة أولاً", "Saved CV limit reached (10). Delete one first"),
 "cap": ("وصلت للحد اليومي للتحويلات (200). جرّب غداً", "Daily conversion limit reached (200). Try again tomorrow"),
 "login": ("سجّل دخولك أولاً", "Please log in first"),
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

OCR_MAX_PAGES = 5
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
            pix = page.get_pixmap(dpi=150, colorspace=pymupdf.csGRAY)
            p = os.path.join(d, f"pg{i}.png"); pix.save(p); del pix
            yield i, p
            os.remove(p)
    else:
        im = ImageOps.exif_transpose(Image.open(src)).convert("L")
        if max(im.size) > 2200: im.thumbnail((2200, 2200))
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


def do_pdf2ppt(src, out):
    import pymupdf, io
    from pptx import Presentation
    from pptx.util import Inches
    doc = pymupdf.open(src)
    if len(doc) > 40: raise ValueError("toomany40")
    prs = Presentation(); W = 13.333
    first = doc[0].rect; prs.slide_width = Inches(W); prs.slide_height = Inches(W * first.height / first.width)
    for page in doc:
        pix = page.get_pixmap(dpi=130)
        buf = io.BytesIO(pix.tobytes("jpg", jpg_quality=82)); del pix
        sl = prs.slides.add_slide(prs.slide_layouts[6])
        sl.shapes.add_picture(buf, 0, 0, width=prs.slide_width, height=prs.slide_height)
    prs.save(out)

def do_ppt2pdf(src, out): do_word2pdf(src, out)

def parse_range(frm, to, n):
    try: a = int(frm); b = int(to)
    except Exception: raise ValueError("range")
    if a < 1 or b < a or a > n: raise ValueError("range")
    return a, min(b, n)

def send_out(out, oe, base, src_size, suffix="", tool=None, fname=None):
    data = io.BytesIO(open(out, "rb").read())
    resp = send_file(data, mimetype=MIME[oe], as_attachment=True, download_name=base + suffix + "." + oe)
    resp.headers["X-Orig-Size"] = str(src_size); resp.headers["X-New-Size"] = str(os.path.getsize(out))
    resp.headers["Access-Control-Expose-Headers"] = "X-Orig-Size, X-New-Size, Content-Disposition"
    uid = _uid()
    if uid and tool: dbm.log(uid, tool, fname, src_size, os.path.getsize(out))
    return resp


def _uid():
    return session.get("uid") if dbm and dbm.enabled() else None

@app.post("/api/signup")
def api_signup():
    if not (dbm and dbm.enabled()): return err("nodb", 503)
    d = request.get_json(force=True, silent=True) or {}
    try:
        uid, name, problem = dbm.create_user(d.get("email"), d.get("name"), d.get("pw"))
    except Exception:
        app.logger.exception("signup failed")
        return err("fail", 500)
    if problem: return err(problem, 409 if problem == "taken" else 400)
    session.clear(); session["uid"] = uid; session["name"] = name; session["email"] = (d.get("email") or "").strip().lower()[:190]
    return jsonify(ok=True, name=name)

@app.post("/api/login")
def api_login():
    if not (dbm and dbm.enabled()): return err("nodb", 503)
    d = request.get_json(force=True, silent=True) or {}
    try:
        r = dbm.verify(d.get("email"), d.get("pw"))
    except Exception:
        app.logger.exception("login failed")
        return err("fail", 500)
    if not r: return err("wrong", 401)
    session.clear(); session["uid"], session["name"], session["email"] = r
    return jsonify(ok=True, name=r[1])

@app.post("/api/logout")
def api_logout():
    session.clear()
    return jsonify(ok=True)

@app.get("/api/me")
def api_me():
    uid = _uid()
    if not uid: return jsonify(logged_in=False, accounts=bool(dbm and dbm.enabled()))
    return jsonify(logged_in=True, accounts=True, name=session.get("name"), email=session.get("email"))

@app.route("/api/cvs", methods=["GET", "POST"])
def api_cvs():
    uid = _uid()
    if not uid: return err("login", 401)
    if request.method == "GET":
        return jsonify(cvs=dbm.list_cvs(uid))
    d = request.get_json(force=True, silent=True) or {}
    try:
        r = dbm.save_cv(uid, d.get("cvname") or (d.get("data") or {}).get("name"), (d.get("data") or {}).get("lang"), d.get("data") or {})
    except ValueError as e:
        return err(str(e) if str(e) in ERR else "fail", 400)
    except Exception:
        app.logger.exception("save cv failed")
        return err("fail", 500)
    if r == "full": return err("full", 400)
    return jsonify(ok=True, id=r)

@app.route("/api/cvs/<int:cv_id>", methods=["GET", "DELETE"])
def api_cv_item(cv_id):
    uid = _uid()
    if not uid: return err("login", 401)
    if request.method == "GET":
        data = dbm.get_cv(uid, cv_id)
        if data is None: return err("fail", 404)
        return jsonify(data=data)
    dbm.delete_cv(uid, cv_id)
    return jsonify(ok=True)

@app.get("/api/history")
def api_history():
    uid = _uid()
    if not uid: return err("login", 401)
    return jsonify(history=dbm.list_history(uid))

@app.get("/api/export")
def api_export():
    uid = _uid()
    if not uid: return err("login", 401)
    data = json.dumps(dbm.export_user(uid), ensure_ascii=False, indent=1)
    return send_file(io.BytesIO(data.encode()), mimetype="application/json", as_attachment=True, download_name="tahwela-data.json")

@app.get("/api/cv/preview/<tpl>")
def api_cv_preview(tpl):
    import cv as cvmod
    lang = "ar" if request.args.get("lang") == "ar" else "en"
    tmp = tempfile.mkdtemp(prefix="cvp_")
    png = os.path.join(tmp, "p.png")
    try:
        cvmod.preview_png(tpl, lang, png)
    except Exception:
        app.logger.exception("cv preview failed")
        return err("fail", 500)
    return send_file(png, mimetype="image/png")

@app.post("/api/cv")
def api_cv():
    from flask import jsonify
    photo_path = None
    try:
        if request.content_type and "multipart/form-data" in request.content_type:
            d = json.loads(request.form.get("data") or "{}")
            pf = request.files.get("photo")
            if pf and pf.filename:
                raw = pf.read()
                if len(raw) > 5 * 1024 * 1024:
                    return jsonify({"ar": "الصورة كبيرة جداً (الحد 5 ميجابايت)", "en": "Photo too large (5 MB max)"}), 400
                import io
                from PIL import Image
                im = Image.open(io.BytesIO(raw)); im.verify()
                tmp_p = tempfile.mkdtemp()
                photo_path = os.path.join(tmp_p, "photo" + (os.path.splitext(secure_filename(pf.filename))[1].lower() or ".jpg"))
                with open(photo_path, "wb") as fh: fh.write(raw)
        else:
            d = request.get_json(force=True, silent=True) or {}
    except Exception:
        d = {}
    if not str(d.get("name") or "").strip():
        return jsonify({"ar": "اكتب الاسم أولاً", "en": "Name is required"}), 400
    if len(json.dumps(d)) > 60000:
        return jsonify(ERR["big"][0] and {"ar": ERR["big"][0], "en": ERR["big"][1]}), 400
    import cv as cvmod
    tmp = tempfile.mkdtemp()
    out = os.path.join(tmp, "cv.pdf")
    try:
        cvmod.cv_pdf(d, out, str(d.get("tpl") or "classic")[:20], photo_path=photo_path)
    except Exception:
        return jsonify({"ar": "تعذّر إنشاء السيرة الذاتية", "en": "Could not create the CV"}), 500
    name = (str(d.get("name") or "CV").strip() or "CV")[:60]
    uid = _uid()
    if uid: dbm.log(uid, "cv-maker", name + ".pdf", None, os.path.getsize(out))
    return send_file(out, as_attachment=True, download_name=name + ".pdf", mimetype="application/pdf")

@app.post("/api/convert/merge")
def merge_pdfs():
    import pymupdf
    fs = [f for f in request.files.getlist("file") if f and f.filename]
    if not fs: return err("nofile")
    if any(not f.filename.lower().endswith(".pdf") for f in fs): return err("badtype")
    if len(fs) < 2: return err("need2")
    wd = tempfile.mkdtemp(prefix="tw_")
    try:
        res = pymupdf.open(); total = 0
        for i, f in enumerate(fs):
            p = os.path.join(wd, f"m{i}.pdf"); f.save(p); total += os.path.getsize(p)
            try:
                d = pymupdf.open(p); res.insert_pdf(d); d.close()
            except Exception:
                return err("fail", 422)
        out = os.path.join(wd, "out.pdf"); res.save(out, garbage=3, deflate=True)
        return send_out(out, "pdf", "merged", total, tool="merge", fname=" + ".join((secure_filename(f.filename) or "file.pdf") for f in fs[:6]))
    finally:
        shutil.rmtree(wd, ignore_errors=True)

@app.post("/api/convert/split")
def split_pdf():
    import pymupdf
    f = request.files.get("file")
    if not f or not f.filename: return err("nofile")
    if not f.filename.lower().endswith(".pdf"): return err("badtype")
    wd = tempfile.mkdtemp(prefix="tw_")
    try:
        p = os.path.join(wd, "in.pdf"); f.save(p)
        try: d = pymupdf.open(p)
        except Exception: return err("fail", 422)
        try: a, b = parse_range(request.form.get("from"), request.form.get("to"), len(d))
        except ValueError: return err("range", 422)
        res = pymupdf.open(); res.insert_pdf(d, from_page=a - 1, to_page=b - 1)
        out = os.path.join(wd, "out.pdf"); res.save(out, garbage=3, deflate=True)
        base = os.path.splitext(secure_filename(f.filename) or "file")[0]
        return send_out(out, "pdf", base, os.path.getsize(p), f"-pages-{a}-{b}", tool="split", fname=secure_filename(request.files["file"].filename or ""))
    finally:
        shutil.rmtree(wd, ignore_errors=True)

_C3D = {}
def do_image_to_3d_route():
    import trimesh
    from PIL import Image, ImageOps
    from gradio_client import Client, handle_file
    f = request.files.get("file")
    if not f or not f.filename: return err("nofile")
    ext = f.filename.rsplit(".", 1)[-1].lower() if "." in f.filename else ""
    if ext not in ("jpg", "jpeg", "png", "webp"): return err("badtype")
    fmt = (request.form.get("format") or "glb").lower()
    if fmt not in ("glb", "obj", "stl"): fmt = "glb"
    tok = os.environ.get("HF_TOKEN")
    if not tok: return err("fail3d", 503)
    wd = tempfile.mkdtemp(prefix="tw_")
    try:
        src = os.path.join(wd, "in." + ext); f.save(src)
        im = ImageOps.exif_transpose(Image.open(src)); im.thumbnail((1024, 1024))
        png = os.path.join(wd, "in.png"); im.convert("RGBA" if im.mode in ("RGBA", "LA") else "RGB").save(png); del im
        import fcntl
        with open("/tmp/tahwela_3d.lock", "w") as lk:
            fcntl.flock(lk, fcntl.LOCK_EX)
            try:
                if "c" not in _C3D: _C3D["c"] = Client("tencent/Hunyuan3D-2", token=tok, verbose=False)
                r = _C3D["c"].submit(caption=None, image=handle_file(png), steps=30, guidance_scale=5.0, seed=1234,
                    octree_resolution=192, check_box_rembg=True, num_chunks=8000, randomize_seed=False,
                    api_name="/shape_generation").result(timeout=240)
            except Exception as e:
                app.logger.warning("3d failed: %s", str(e)[:200])
                return err("quota3d" if "quota" in str(e).lower() or "limit" in str(e).lower() else "fail3d", 503)
        glb = r[0]["value"] if isinstance(r[0], dict) else r[0]
        out = os.path.join(wd, "out." + fmt)
        if fmt == "glb": shutil.copy(glb, out)
        else:
            m = trimesh.load(glb, force="mesh"); m.merge_vertices(); m.export(out); del m
        base = os.path.splitext(secure_filename(f.filename) or "model")[0]
        return send_out(out, fmt, base, os.path.getsize(src), tool="image-to-3d", fname=secure_filename(request.files["file"].filename or ""))
    finally:
        shutil.rmtree(wd, ignore_errors=True)

@app.post("/api/convert/image-to-3d")
def image_to_3d(): return do_image_to_3d_route()

import threading
_HEAVY = threading.Lock()
def heavy(fn):
    def w(src, out):
        with _HEAVY: return fn(src, out)
    return w

def _eng():
    import eng; return eng
def _d(out): return os.path.dirname(out)
def e_dwg2dxf(src, out): _eng().dwg_to_dxf(src, out)
def e_dxf2pdf(src, out): _eng().dxf_render(src, out, "pdf")
def e_dwg2pdf(src, out):
    t = os.path.join(_d(out), "t.dxf"); _eng().dwg_to_dxf(src, t); _eng().dxf_render(t, out, "pdf")
def e_dxf2geo(src, out): _eng().dxf_to_geojson(src, out)
def e_dwg2geo(src, out):
    t = os.path.join(_d(out), "t.dxf"); _eng().dwg_to_dxf(src, t); _eng().dxf_to_geojson(t, out)
def e_gis2dxf(src, out): _eng().gis_to_dxf(src, out)
def e_gis2geo(src, out): _eng().gis_to_geojson(src, out)
def e_dxf2dgn(src, out): _eng().dxf_to_dgn(src, out)
def e_ifc2geo(src, out): _eng().ifc_to_geojson(src, out)
def e_ifc2glb(src, out): _eng().ifc_to_glb(src, out, "glb")
def e_geo2ifc(src, out): _eng().geojson_to_ifc(src, out)
def e_dxf2gis(src, out, fmt): _eng().dxf_to_gis(src, out, fmt)
def e_dwg2gis(src, out, fmt):
    t = os.path.join(_d(out), "t.dxf"); _eng().dwg_to_dxf(src, t); _eng().dxf_to_gis(t, out, fmt)
def e_dgn2gis(src, out, fmt): _eng().gis_to_gis(src, out, fmt)
def e_ifc2gis(src, out, fmt): _eng().ifc_to_gis(src, out, fmt)
def e_dxf2dwg(src, out): _eng().dxf_to_dwg(src, out)
def e_dgn2dwg(src, out): _eng().dgn_to_dwg(src, out)
def e_dgn2dxf(src, out): _eng().dgn_to_dxf(src, out)
def e_dwg2dgn(src, out): _eng().dwg_to_dgn(src, out)
def e_dgn2dgn(src, out): _eng().dgn_to_dgn(src, out)
GISX = ["geojson", "json", "kml", "gpkg", "zip"]
def e_pptx2idml(src, out):
    import pptx2idml; pptx2idml.pptx_to_idml(src, out)
ENG_TOOLS = {
 "pptx-to-idml": (["pptx"], "idml", e_pptx2idml),
 "dwg-to-dxf": (["dwg"], "dxf", e_dwg2dxf), "dwg-to-pdf": (["dwg"], "pdf", e_dwg2pdf),
 "dxf-to-pdf": (["dxf"], "pdf", e_dxf2pdf), "dxf-to-dgn": (["dxf"], "dgn", e_dxf2dgn),
 "dxf-to-dwg": (["dxf"], "dwg", e_dxf2dwg),
 "dgn-to-dxf": (["dgn"], "dxf", e_dgn2dxf), "dgn-to-dwg": (["dgn"], "dwg", e_dgn2dwg),
 "dwg-to-dgn": (["dwg"], "dgn", e_dwg2dgn), "dgn-to-dgn": (["dgn"], "dgn", e_dgn2dgn),
 "gis-to-dxf": (GISX, "dxf", e_gis2dxf), "gis-to-ifc": (GISX, "ifc", e_geo2ifc),
 "ifc-to-glb": (["ifc"], "glb", e_ifc2glb),
 # legacy ids kept for cached pages
 "dwg-to-geojson": (["dwg"], "geojson", e_dwg2geo), "dxf-to-geojson": (["dxf"], "geojson", e_dxf2geo),
 "dgn-to-geojson": (["dgn"], "geojson", e_gis2geo), "ifc-to-geojson": (["ifc"], "geojson", e_ifc2geo),
 "geojson-to-dxf": (GISX, "dxf", e_gis2dxf), "geojson-to-ifc": (GISX, "ifc", e_geo2ifc),
}
GIS_OUT_TOOLS = {
 "dwg-to-gis": (["dwg"], e_dwg2gis), "dxf-to-gis": (["dxf"], e_dxf2gis),
 "dgn-to-gis": (["dgn"], e_dgn2gis), "ifc-to-gis": (["ifc"], e_ifc2gis),
}
for _k, (_exts, _f) in GIS_OUT_TOOLS.items():
    ENG_TOOLS[_k] = (_exts, "geojson", (lambda f: lambda s, o: f(s, o, "geojson"))(_f))
ENG_TOOLS = {k: (a, b, heavy(c)) for k, (a, b, c) in ENG_TOOLS.items()}

TOOLS = {
 "pdf-to-word":  (["pdf"], "docx", do_pdf2word),
 "word-to-pdf":  (["docx", "doc"], "pdf", do_word2pdf),
 "pdf-to-excel": (["pdf"], "xlsx", do_pdf2excel),
 "excel-to-pdf": (["xlsx", "xls"], "pdf", do_excel2pdf),
 "ppt-to-pdf": (["pptx", "ppt"], "pdf", do_ppt2pdf),
 "pdf-to-ppt": (["pdf"], "pptx", do_pdf2ppt),
 "image-to-word": (["jpg", "jpeg", "png"], "docx", ocr_to_docx),
 "image-to-excel": (["jpg", "jpeg", "png"], "xlsx", ocr_to_xlsx),
 "compress":     (["pdf", "jpg", "jpeg", "png"], None, do_compress),
}
MIME = {"dxf":"application/dxf","dgn":"application/octet-stream","dwg":"application/acad","ifc":"application/x-step","geojson":"application/geo+json","zip":"application/zip","gpkg":"application/geopackage+sqlite3","kml":"application/vnd.google-earth.kml+xml","idml":"application/vnd.adobe.indesign-idml-package","glb":"model/gltf-binary","obj":"text/plain","stl":"model/stl","pptx":"application/vnd.openxmlformats-officedocument.presentationml.presentation","pdf":"application/pdf","docx":"application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "xlsx":"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet","jpg":"image/jpeg","jpeg":"image/jpeg","png":"image/png"}

TOOLS.update(ENG_TOOLS)

@app.post("/api/convert/<tool>")
def convert(tool):
    if tool not in TOOLS: return err("fail", 404)
    uid = _uid()
    if uid:
        try:
            if dbm.over_cap(uid): return err("cap", 429)
        except Exception:
            pass
    f = request.files.get("file")
    if not f or not f.filename: return err("nofile")
    exts, outext, fn = TOOLS[tool]
    if tool in GIS_OUT_TOOLS:
        fmt = (request.args.get("fmt") or "geojson").lower()
        if fmt not in ("shp", "gdb", "gpkg", "kml", "geojson"): return err("badtype")
        outext = "zip" if fmt in ("shp", "gdb") else fmt
        _bf = GIS_OUT_TOOLS[tool][1]
        fn = heavy(lambda s, o, f2=_bf, m=fmt: f2(s, o, m))
    name = secure_filename(f.filename) or "file"
    ext = f.filename.rsplit(".", 1)[-1].lower() if "." in f.filename else ""
    if ext not in exts: return err("badtype")
    wd = tempfile.mkdtemp(prefix="tw_")
    keep = False
    try:
        src = os.path.join(wd, "in_" + uuid.uuid4().hex[:6] + "." + ext)
        f.save(src)
        oe = outext or ext
        out = os.path.join(wd, "out." + oe)
        if request.args.get("bg") == "1":
            _job_gc()
            jid = uuid.uuid4().hex[:12]
            JOBS[jid] = {"status": "running", "ts": time.time(), "dir": wd, "oe": oe, "uid": uid, "tool": tool, "name": name}
            threading.Thread(target=_run_job, args=(jid, fn, src, out), daemon=True).start()
            keep = True
            return jsonify(job=jid)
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
        if uid: dbm.log(uid, tool, name, os.path.getsize(src), os.path.getsize(out))
        return resp
    finally:
        if not keep: shutil.rmtree(wd, ignore_errors=True)


JOBS = {}
JOB_TTL = 900

def _job_gc():
    now = time.time()
    for jid, j in list(JOBS.items()):
        if now - j.get("ts", now) > JOB_TTL:
            shutil.rmtree(j.get("dir") or "", ignore_errors=True)
            JOBS.pop(jid, None)

def _run_job(jid, fn, src, out):
    j = JOBS.get(jid)
    if not j: return
    try:
        fn(src, out)
        if not os.path.exists(out): raise RuntimeError("no output")
        try:
            rp = out + ".report.json"
            if os.path.exists(rp): j["report"] = json.load(open(rp, encoding="utf-8"))
        except Exception:
            pass
        base = os.path.splitext(j["name"])[0] or "file"
        j.update(status="done", dl=base + "." + j["oe"], orig=os.path.getsize(src), new=os.path.getsize(out))
    except ValueError as e:
        j.update(status="error", code=str(e) if str(e) in ERR else "fail", dbg=repr(e)[:200])
    except Exception as e:
        app.logger.exception("bg convert failed")
        j.update(status="error", code="fail", dbg=repr(e)[:200])

@app.get("/api/job/<jid>")
def job_status(jid):
    j = JOBS.get(jid)
    if not j: return err("fail", 404)
    if j.get("status") == "error":
        c = j.get("code", "fail")
        ar, en = ERR.get(c, ERR["fail"])
        return jsonify(status="error", error=c, ar=ar, en=en, dbg=j.get("dbg"))
    resp = {"status": j.get("status", "running")}
    if j.get("report"): resp["report"] = j["report"]
    return jsonify(**resp)

@app.get("/api/job/<jid>/download")
def job_download(jid):
    j = JOBS.get(jid)
    if not j or j.get("status") != "done": return err("fail", 404)
    out = os.path.join(j["dir"], "out." + j["oe"])
    if not os.path.exists(out): return err("fail", 404)
    data = io.BytesIO(open(out, "rb").read())
    resp = send_file(data, mimetype=MIME[j["oe"]], as_attachment=True, download_name=j["dl"])
    resp.headers["X-Orig-Size"] = str(j["orig"])
    resp.headers["X-New-Size"] = str(j["new"])
    resp.headers["Access-Control-Expose-Headers"] = "X-Orig-Size, X-New-Size, Content-Disposition"
    try:
        if j.get("uid"): dbm.log(j["uid"], j["tool"], j["name"], j["orig"], j["new"])
    except Exception:
        pass
    shutil.rmtree(j["dir"], ignore_errors=True)
    JOBS.pop(jid, None)
    return resp

@app.errorhandler(413)
def big(e):
    return jsonify(error="big", ar="الملف أكبر من 30 ميجا", en="File is larger than 30 MB"), 413

@app.get("/")
def index(): return send_file("index.html")

@app.get("/healthz")
def hz(): return "ok"

if __name__ == "__main__":
    app.run("0.0.0.0", int(os.environ.get("PORT", 8080)))

