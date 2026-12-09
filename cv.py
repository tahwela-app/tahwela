"""CV maker for Tahwela: form data -> styled PDF via PyMuPDF Story (local fonts, no external services).

ATS-friendly templates: single column, standard section headings, real selectable text,
no tables, no images, no icons. Templates differ only in typography and color.
"""
import os, html
import pymupdf

NOTO = "/usr/share/fonts/truetype/noto"

L = {
    "ar": {"summary": "نبذة", "exp": "الخبرة العملية", "edu": "التعليم", "skills": "المهارات", "langs": "اللغات",
           "now": "حتى الآن", "dir": "rtl"},
    "en": {"summary": "Summary", "exp": "Work Experience", "edu": "Education", "skills": "Skills", "langs": "Languages",
           "now": "Present", "dir": "ltr"},
}

# Original template designs. Each: fonts per lang (regular, bold), accent color,
# header alignment, and heading style. All are single-column, standard-heading layouts.
TEMPLATES = {
    "classic": {
        "label": ("كلاسيك", "Classic"),
        "fonts": {"ar": ("NotoNaskhArabic-Regular.ttf", "NotoNaskhArabic-Bold.ttf"),
                  "en": ("NotoSans-Regular.ttf", "NotoSans-Bold.ttf")},
        "accent": "#0f766e", "ink": "#1f2937", "muted": "#6b7280",
        "header_center": False, "heading_rule": True, "upper": False,
        "size": 10.5, "lead": 1.45, "h2size": 12.5, "margin": 56,
    },
    "formal": {
        "label": ("رسمي", "Formal"),
        "fonts": {"ar": ("NotoNaskhArabic-Regular.ttf", "NotoNaskhArabic-Bold.ttf"),
                  "en": ("NotoSerif-Regular.ttf", "NotoSerif-Bold.ttf")},
        "accent": "#111827", "ink": "#111827", "muted": "#4b5563",
        "header_center": True, "heading_rule": True, "upper": False,
        "size": 10.5, "lead": 1.5, "h2size": 12, "margin": 60,
    },
    "modern": {
        "label": ("عصري", "Modern"),
        "fonts": {"ar": ("NotoSansArabic-Regular.ttf", "NotoSansArabic-Bold.ttf"),
                  "en": ("NotoSans-Regular.ttf", "NotoSans-Bold.ttf")},
        "accent": "#1d4ed8", "ink": "#111827", "muted": "#6b7280",
        "header_center": False, "heading_rule": False, "upper": False,
        "size": 10.5, "lead": 1.5, "h2size": 13, "margin": 56,
    },
    "compact": {
        "label": ("مكثّف", "Compact"),
        "fonts": {"ar": ("NotoSansArabic-Regular.ttf", "NotoSansArabic-Bold.ttf"),
                  "en": ("NotoSans-Regular.ttf", "NotoSans-Bold.ttf")},
        "accent": "#374151", "ink": "#1f2937", "muted": "#6b7280",
        "header_center": False, "heading_rule": True, "upper": True,
        "size": 10, "lead": 1.35, "h2size": 11, "margin": 48,
    },
}
TPL_IDS = list(TEMPLATES)


def _e(s, n=400):
    return html.escape(str(s or "")[:n])


def _clip(v, n):
    return str(v or "")[:n]


def build_html(d):
    """Shared content for every template: standard headings in a fixed order."""
    lang = "ar" if d.get("lang") == "ar" else "en"
    t = L[lang]
    parts = []
    parts.append('<div class="hdr"><h1>%s</h1>' % _e(d.get("name"), 90))
    if d.get("title"): parts.append('<div class="role">%s</div>' % _e(d.get("title"), 90))
    contact = [x for x in (d.get("email"), d.get("phone"), d.get("city")) if x]
    if contact: parts.append('<div class="contact">%s</div>' % _e("  •  ".join(contact), 200))
    parts.append("</div>")
    if d.get("summary"):
        parts.append("<h2>%s</h2><p>%s</p>" % (t["summary"], _e(d.get("summary"), 1500)))
    exp = (d.get("exp") or [])[:10]
    if exp:
        parts.append("<h2>%s</h2>" % t["exp"])
        for j in exp:
            head = " • ".join(x for x in (_clip(j.get("title"), 90), _clip(j.get("company"), 90)) if x)
            frm, to = _clip(j.get("from"), 20), _clip(j.get("to"), 20) or t["now"]
            dates = " - ".join(x for x in (frm, to) if x)
            parts.append('<div class="job"><div class="jhead"><b>%s</b> <span class="dates">%s</span></div>' % (_e(head), _e(dates)))
            if j.get("desc"): parts.append("<p>%s</p>" % _e(j.get("desc"), 1200))
            parts.append("</div>")
    edu = (d.get("edu") or [])[:6]
    if edu:
        parts.append("<h2>%s</h2>" % t["edu"])
        for j in edu:
            line = " • ".join(x for x in (_clip(j.get("degree"), 90), _clip(j.get("school"), 90)) if x)
            yr = _clip(j.get("year"), 20)
            parts.append('<div class="job"><div class="jhead"><b>%s</b> <span class="dates">%s</span></div></div>' % (_e(line), _e(yr)))
    skills = [s.strip()[:40] for s in str(d.get("skills") or "").replace("،", ",").split(",") if s.strip()][:25]
    if skills: parts.append("<h2>%s</h2><p>%s</p>" % (t["skills"], _e(" • ".join(skills), 800)))
    langs = [s.strip()[:40] for s in str(d.get("langs") or "").replace("،", ",").split(",") if s.strip()][:10]
    if langs: parts.append("<h2>%s</h2><p>%s</p>" % (t["langs"], _e(" • ".join(langs), 400)))
    return '<div dir="%s">%s</div>' % (t["dir"], "".join(parts)), lang


def _css(tpl, lang):
    reg, bold = tpl["fonts"][lang]
    align = "center" if tpl["header_center"] else ("right" if lang == "ar" else "left")
    rule = "border-bottom: 1.2pt solid %s; padding-bottom: 2pt;" % tpl["accent"] if tpl["heading_rule"] else ""
    upper = "text-transform: uppercase; letter-spacing: 0.8pt;" if tpl["upper"] and lang == "en" else ""
    return """
    @font-face {font-family: cv; src: url(%s);}
    @font-face {font-family: cv; font-weight: bold; src: url(%s);}
    * {font-family: cv; font-size: %spt; color: %s; line-height: %s;}
    .hdr {text-align: %s; margin-bottom: 8pt;}
    h1 {font-size: 22pt; color: %s; margin: 0 0 2pt 0;}
    .role {font-size: 13pt; color: %s; margin-bottom: 3pt;}
    .contact {font-size: 9.5pt; color: %s;}
    h2 {font-size: %spt; color: %s; %s %s margin: 11pt 0 5pt 0;}
    p {margin: 2pt 0;}
    .job {margin-bottom: 6pt;}
    .jhead {margin-bottom: 1pt;}
    .dates {color: %s; font-size: 9.5pt;}
    """ % (reg, bold, tpl["size"], tpl["ink"], tpl["lead"], align,
           tpl["accent"], tpl["ink"], tpl["muted"], tpl["h2size"], tpl["accent"], rule, upper, tpl["muted"])


def cv_pdf(d, out, tpl_id="classic"):
    tpl = TEMPLATES.get(tpl_id) or TEMPLATES["classic"]
    body, lang = build_html(d)
    arch = pymupdf.Archive(NOTO)
    story = pymupdf.Story(html=body, user_css=_css(tpl, lang), archive=arch)
    W, Hh = pymupdf.paper_size("a4")
    M = tpl["margin"]
    mediabox = pymupdf.Rect(0, 0, W, Hh)
    where = pymupdf.Rect(M, M, W - M, Hh - M)
    writer = pymupdf.DocumentWriter(out)
    while True:
        dev = writer.begin_page(mediabox)
        more, _ = story.place(where)
        story.draw(dev)
        writer.end_page()
        if not more: break
    writer.close()
    doc = pymupdf.open(out)
    try: doc.subset_fonts()
    except Exception: pass
    doc.save(out + ".s", garbage=4, deflate=True)
    doc.close()
    os.replace(out + ".s", out)


SAMPLES = {
    "ar": {"lang": "ar", "name": "سارة محمد أحمد", "title": "مهندسة برمجيات", "email": "sara@example.com",
           "phone": "+971 50 123 4567", "city": "دبي",
           "summary": "مهندسة برمجيات بخبرة ست سنوات في تطوير تطبيقات الويب وقيادة فرق صغيرة.",
           "exp": [{"title": "مهندسة برمجيات أولى", "company": "شركة التقنية المتحدة", "from": "2021", "to": "",
                    "desc": "قيادة تطوير منصة التحويلات وتحسين زمن الاستجابة بنسبة 40٪."},
                   {"title": "مطورة ويب", "company": "استوديو الرقم", "from": "2018", "to": "2021",
                    "desc": "بناء واجهات مستخدم ثنائية اللغة لثلاثة منتجات."}],
           "edu": [{"degree": "بكالوريوس علوم الحاسب", "school": "جامعة القاهرة", "year": "2018"}],
           "skills": "بايثون، جافاسكريبت، قواعد البيانات، القيادة", "langs": "العربية، الإنجليزية"},
    "en": {"lang": "en", "name": "Sara Mohamed Ahmed", "title": "Software Engineer", "email": "sara@example.com",
           "phone": "+971 50 123 4567", "city": "Dubai",
           "summary": "Software engineer with six years of experience building web applications and leading small teams.",
           "exp": [{"title": "Senior Software Engineer", "company": "United Tech Co", "from": "2021", "to": "",
                    "desc": "Led development of the conversions platform and cut response time by 40%."},
                   {"title": "Web Developer", "company": "Digital Studio", "from": "2018", "to": "2021",
                    "desc": "Built bilingual user interfaces for three products."}],
           "edu": [{"degree": "BSc Computer Science", "school": "Cairo University", "year": "2018"}],
           "skills": "Python, JavaScript, Databases, Leadership", "langs": "Arabic, English"},
}

_preview_cache = {}


def preview_png(tpl_id, lang, out):
    """First-page preview image of a sample CV for the template picker."""
    import tempfile
    key = (tpl_id if tpl_id in TEMPLATES else "classic", "ar" if lang == "ar" else "en")
    if key in _preview_cache:
        with open(_preview_cache[key], "rb") as f:
            return f.read()
    tmp = tempfile.mkdtemp(prefix="cvp_")
    pdf = os.path.join(tmp, "p.pdf")
    cv_pdf(SAMPLES[key[1]], pdf, key[0])
    doc = pymupdf.open(pdf)
    pix = doc[0].get_pixmap(matrix=pymupdf.Matrix(0.62, 0.62))
    pix.save(out)
    doc.close()
    _preview_cache[key] = out
    with open(out, "rb") as f:
        return f.read()
