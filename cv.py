"""CV maker for Tahwela: form data -> styled PDF via PyMuPDF Story (local fonts, no external services).

ATS-friendly templates: single column, standard section headings, real selectable text,
no tables, no images, no icons. Templates differ only in typography and color.
"""
import os, html, tempfile
import pymupdf

NOTO = "/usr/share/fonts/truetype/noto"
DEJAVU = "/usr/share/fonts/truetype/dejavu"

L = {
    "ar": {"summary": "نبذة", "exp": "الخبرة العملية", "edu": "التعليم", "skills": "المهارات", "langs": "اللغات",
           "contact": "التواصل", "now": "حتى الآن", "dir": "rtl"},
    "en": {"summary": "Summary", "exp": "Work Experience", "edu": "Education", "skills": "Skills", "langs": "Languages",
           "contact": "Contact", "now": "Present", "dir": "ltr"},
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


def cv_pdf(d, out, tpl_id="classic", photo_path=None):
    if tpl_id in RICH:
        return rich_pdf(d, out, tpl_id, photo_path)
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
           "summary": "مهندسة برمجيات بخبرة ست سنوات في تطوير تطبيقات الويب وقيادة فرق صغيرة. أهتم بجودة الكود وتجربة المستخدم، وعملت على منتجات عربية وإنجليزية من الفكرة حتى الإطلاق.",
           "exp": [{"title": "مهندسة برمجيات أولى", "company": "شركة التقنية المتحدة", "from": "2021", "to": "",
                    "desc": "قيادة تطوير منصة التحويلات وتحسين زمن الاستجابة بنسبة 40٪. إدارة فريق من أربعة مطورين ومراجعة الكود ووضع معايير الاختبار والنشر."},
                   {"title": "مطورة ويب", "company": "استوديو الرقم", "from": "2018", "to": "2021",
                    "desc": "بناء واجهات مستخدم ثنائية اللغة لثلاثة منتجات. تحسين سرعة التحميل الأولي إلى النصف وتطبيق تصميم متجاوب على كل الشاشات."},
                   {"title": "مطورة مبتدئة", "company": "شركة آفاق للبرمجيات", "from": "2016", "to": "2018",
                    "desc": "تطوير صفحات تعريفية ولوحات تحكم داخلية وربطها بواجهات برمجية خارجية."}],
           "edu": [{"degree": "بكالوريوس علوم الحاسب", "school": "جامعة القاهرة", "year": "2016"}],
           "skills": "بايثون، جافاسكريبت، قواعد البيانات، القيادة، تصميم الواجهات، إدارة الفرق", "langs": "العربية، الإنجليزية"},
    "en": {"lang": "en", "name": "Sara Mohamed Ahmed", "title": "Software Engineer", "email": "sara@example.com",
           "phone": "+971 50 123 4567", "city": "Dubai",
           "summary": "Software engineer with six years of experience building web applications and leading small teams. I care about code quality and user experience, and I have shipped Arabic and English products from idea to launch.",
           "exp": [{"title": "Senior Software Engineer", "company": "United Tech Co", "from": "2021", "to": "",
                    "desc": "Led development of the conversions platform and cut response time by 40%. Managed a team of four developers, ran code reviews, and set testing and release standards."},
                   {"title": "Web Developer", "company": "Digital Studio", "from": "2018", "to": "2021",
                    "desc": "Built bilingual user interfaces for three products. Cut initial load time in half and rolled out responsive design across all screen sizes."},
                   {"title": "Junior Developer", "company": "Afaq Software", "from": "2016", "to": "2018",
                    "desc": "Developed marketing pages and internal dashboards and connected them to external APIs."}],
           "edu": [{"degree": "BSc Computer Science", "school": "Cairo University", "year": "2016"}],
           "skills": "Python, JavaScript, Databases, Leadership, UI Design, Team Management", "langs": "Arabic, English"},
}

_preview_cache = {}


def preview_png(tpl_id, lang, out):
    """First-page preview image of a sample CV for the template picker."""
    import tempfile
    key = (tpl_id if (tpl_id in TEMPLATES or tpl_id in RICH) else "classic", "ar" if lang == "ar" else "en")
    if key in _preview_cache:
        with open(_preview_cache[key], "rb") as f:
            data = f.read()
        with open(out, "wb") as f:
            f.write(data)
        return data
    tmp = tempfile.mkdtemp(prefix="cvp_")
    pdf = os.path.join(tmp, "p.pdf")
    photo = None
    if key[0] in RICH:
        photo = os.path.join(tmp, "av.png")
        sample_avatar(photo, RICH[key[0]]["accent"])
    cv_pdf(SAMPLES[key[1]], pdf, key[0], photo)
    doc = pymupdf.open(pdf)
    pix = doc[0].get_pixmap(matrix=pymupdf.Matrix(0.62, 0.62))
    pix.save(out)
    doc.close()
    _preview_cache[key] = out
    with open(out, "rb") as f:
        return f.read()


# ---------------------------------------------------------------------------
# Rich designed templates: light accent colors, rules, sidebar, optional photo.
# Reading order stays ATS-sensible: header (name/contact) -> main column
# (summary, experience, education) -> side column (skills, languages).
# Tables are wrapped dir="ltr" so cell placement is deterministic; text inside
# cells carries its own dir.

RICH = {
    "nile":     {"label": ("نيل", "Nile"),     "accent": "#0f766e", "band": "#e7f4f1", "side": "#f2faf8", "ink": "#1f2937", "muted": "#64748b",
                 "fonts": {"ar": ("NotoSansArabic-Regular.ttf", "NotoSansArabic-Bold.ttf"), "en": ("NotoSans-Regular.ttf", "NotoSans-Bold.ttf")}},
    "sand":     {"label": ("رمل", "Sand"),     "accent": "#9a3412", "band": "#faf1e6", "side": "#fdf8f0", "ink": "#292524", "muted": "#78716c",
                 "fonts": {"ar": ("NotoNaskhArabic-Regular.ttf", "NotoNaskhArabic-Bold.ttf"), "en": ("NotoSerif-Regular.ttf", "NotoSerif-Bold.ttf")}},
    "navy":     {"label": ("كحلي", "Navy"),    "accent": "#1e3a5f", "band": "#e9eef5", "side": "#f3f6fa", "ink": "#111827", "muted": "#6b7280",
                 "fonts": {"ar": ("NotoNaskhArabic-Regular.ttf", "NotoNaskhArabic-Bold.ttf"), "en": ("NotoSans-Regular.ttf", "NotoSans-Bold.ttf")}},
    "olive":    {"label": ("زيتون", "Olive"),  "accent": "#4d7c0f", "band": "#f0f5e4", "side": "#f7faf0", "ink": "#1f2937", "muted": "#6b7280",
                 "fonts": {"ar": ("NotoSansArabic-Regular.ttf", "NotoSansArabic-Bold.ttf"), "en": ("NotoSans-Regular.ttf", "NotoSans-Bold.ttf")}},
    "plum":     {"label": ("عنابي", "Plum"),   "accent": "#8b2e4a", "band": "#f8ebef", "side": "#fbf3f5", "ink": "#1f2937", "muted": "#6b7280",
                 "fonts": {"ar": ("NotoSansArabic-Regular.ttf", "NotoSansArabic-Bold.ttf"), "en": ("NotoSerif-Regular.ttf", "NotoSerif-Bold.ttf")}},
    "charcoal": {"label": ("فحمي", "Charcoal"), "accent": "#374151", "band": "#eef0f2", "side": "#f5f6f7", "ink": "#111827", "muted": "#6b7280",
                 "fonts": {"ar": ("NotoSansArabic-Regular.ttf", "NotoSansArabic-Bold.ttf"), "en": ("NotoSans-Regular.ttf", "NotoSans-Bold.ttf")}},
}
RICH_IDS = list(RICH)
SIDEBAR_W = 218  # pt; full-height sidebar column painted by rich_pdf


def _tags(items, bg, fg):
    return " ".join(
        '<span style="background-color:%s; color:%s; font-size:8.5pt;">&nbsp;%s&nbsp;</span>' % (bg, fg, _e(s, 40))
        for s in items)


def _split_list(v, n):
    return [s.strip()[:40] for s in str(v or "").replace("،", ",").split(",") if s.strip()][:n]


def _rich_html(d, tpl, has_photo):
    lang = "ar" if d.get("lang") == "ar" else "en"
    t = L[lang]
    a, band, side, ink, muted = tpl["accent"], tpl["band"], tpl["side"], tpl["ink"], tpl["muted"]
    dr = t["dir"]

    def h2(txt, small=False):
        sz = "11pt" if small else "13.5pt"
        return ('<h2 style="font-size:%s; color:%s; border-bottom:1pt solid %s; padding-bottom:2pt; margin:13pt 0 6pt 0;">%s</h2>'
                % (sz, a, a, txt))

    # Sidebar column: photo, name, title, contact, skills, languages. It floats
    # first in document order, so extracted text starts with the name (ATS-friendly).
    # Its full-height background is painted on the page by rich_pdf afterwards.
    sidebar = []
    if has_photo:
        sidebar.append('<p style="text-align:center; margin:14pt 0 4pt 0;"><img src="photo.png" width="100"/></p>')
    sidebar.append('<h1 style="font-size:16.5pt; color:%s; text-align:center; margin:6pt 0 1pt 0;">%s</h1>' % (a, _e(d.get("name"), 90)))
    if d.get("title"):
        sidebar.append('<p style="font-size:10.5pt; color:%s; text-align:center; margin:0 0 4pt 0;">%s</p>' % (ink, _e(d.get("title"), 90)))
    contact = [x for x in (("✉", d.get("email")), ("☎", d.get("phone")), ("⌂", d.get("city"))) if x[1]]
    if contact:
        sidebar.append(h2(t["contact"], small=True))
        for ic, v in contact:
            sidebar.append('<p style="font-size:8.5pt; color:%s; margin:2pt 0;"><span style="font-family:ic; color:%s;">%s</span> %s</p>'
                           % (ink, a, ic, _e(v, 60)))
    skills = _split_list(d.get("skills"), 12)
    if skills:
        sidebar.append(h2(t["skills"], small=True))
        sidebar.append('<p style="line-height:2.1;">%s</p>' % _tags(skills, a, "#ffffff"))
    langs = _split_list(d.get("langs"), 6)
    if langs:
        sidebar.append(h2(t["langs"], small=True))
        sidebar.append('<p style="line-height:2.1;">%s</p>' % _tags(langs, a, "#ffffff"))

    # Main column: summary, experience, education.
    main = []
    if d.get("summary"):
        main.append(h2(t["summary"]) + '<p style="font-size:10.5pt; color:%s;">%s</p>' % (ink, _e(d.get("summary"), 1500)))
    exp = (d.get("exp") or [])[:10]
    if exp:
        main.append(h2(t["exp"]))
        for j in exp:
            head = " • ".join(x for x in (_clip(j.get("title"), 90), _clip(j.get("company"), 90)) if x)
            frm, to = _clip(j.get("from"), 20), _clip(j.get("to"), 20) or t["now"]
            dates = " - ".join(x for x in (frm, to) if x)
            main.append('<div style="margin-bottom:12pt;"><b style="color:%s; font-size:11pt;">%s</b> <span style="color:%s; font-size:9pt;">%s</span>' % (ink, _e(head), muted, _e(dates)))
            if j.get("desc"):
                main.append('<p style="font-size:10.5pt; color:%s; margin:2pt 0;">%s</p>' % (ink, _e(j.get("desc"), 1200)))
            main.append("</div>")
    edu = (d.get("edu") or [])[:6]
    if edu:
        main.append(h2(t["edu"]))
        for j in edu:
            line = " • ".join(x for x in (_clip(j.get("degree"), 90), _clip(j.get("school"), 90)) if x)
            main.append('<div style="margin-bottom:6pt;"><b style="color:%s;">%s</b> <span style="color:%s; font-size:9pt;">%s</span></div>'
                        % (ink, _e(line), muted, _e(_clip(j.get("year"), 20))))

    # Two independent columns rendered as separate stories into separate page
    # rects by rich_pdf (MuPDF Story does not flow block content beside floats,
    # and tall two-cell tables fail to split). Sidebar is placed first so the
    # extracted text order is: name, title, contact, skills, languages, then
    # summary, experience, education.
    side_div = '<div dir="%s" style="padding:0 13pt;">%s</div>' % (dr, "".join(sidebar))
    main_div = '<div dir="%s" style="padding:26pt 26pt 0 26pt;">%s</div>' % (dr, "".join(main))
    return side_div, main_div, lang


def _rich_css(tpl, lang):
    reg, bold = tpl["fonts"][lang]
    return """
    @font-face {font-family: cv; src: url(%s);}
    @font-face {font-family: cv; font-weight: bold; src: url(%s);}
    @font-face {font-family: ic; src: url(DejaVuSans.ttf);}
    * {font-family: cv, ic; font-size: 10pt; color: %s; line-height: 1.6;}
    p {margin: 2pt 0;}
    table {border-collapse: collapse;}
    """ % (reg, bold, tpl["ink"])


def circle_photo(src, out_png, ring_hex, size=320):
    """Crop to square, mask to circle, add a thin accent ring. Server-side only, never stored."""
    from PIL import Image, ImageDraw, ImageOps
    im = ImageOps.exif_transpose(Image.open(src)).convert("RGB")
    w, h = im.size
    s = min(w, h)
    im = im.crop(((w - s) // 2, (h - s) // 2, (w + s) // 2, (h + s) // 2)).resize((size, size))
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, size, size), fill=255)
    out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    out.paste(im, (0, 0), mask)
    ring = ImageDraw.Draw(out)
    r = tuple(int(ring_hex.lstrip("#")[i:i+2], 16) for i in (0, 2, 4))
    for i in range(6):
        ring.ellipse((i, i, size - 1 - i, size - 1 - i), outline=r)
    out.save(out_png)


def rich_pdf(d, out, tpl_id, photo_path=None):
    import shutil
    tpl = RICH.get(tpl_id) or RICH["nile"]
    tmp = tempfile.mkdtemp(prefix="cvr_")
    archdir = os.path.join(tmp, "arch")
    os.makedirs(archdir)
    for f in {tpl["fonts"]["ar"][0], tpl["fonts"]["ar"][1], tpl["fonts"]["en"][0], tpl["fonts"]["en"][1]}:
        os.symlink(os.path.join(NOTO, f), os.path.join(archdir, f))
    os.symlink(os.path.join(DEJAVU, "DejaVuSans.ttf"), os.path.join(archdir, "DejaVuSans.ttf"))
    has_photo = False
    if photo_path:
        try:
            circle_photo(photo_path, os.path.join(archdir, "photo.png"), tpl["accent"])
            has_photo = True
        except Exception:
            has_photo = False
    side_html, main_html, lang = _rich_html(d, tpl, has_photo)
    W, Hh = pymupdf.paper_size("a4")
    if lang == "ar":
        side_rect = pymupdf.Rect(W - SIDEBAR_W, 0, W, Hh)
        main_rect = pymupdf.Rect(0, 0, W - SIDEBAR_W, Hh)
    else:
        side_rect = pymupdf.Rect(0, 0, SIDEBAR_W, Hh)
        main_rect = pymupdf.Rect(SIDEBAR_W, 0, W, Hh)
    css = _rich_css(tpl, lang)
    arch = pymupdf.Archive(archdir)
    side_story = pymupdf.Story(html=side_html, user_css=css, archive=arch)
    main_story = pymupdf.Story(html=main_html, user_css=css, archive=arch)
    writer = pymupdf.DocumentWriter(out)
    more_s, more_m = 1, 1
    while more_s or more_m:
        dev = writer.begin_page(pymupdf.Rect(0, 0, W, Hh))
        if more_s:
            more_s, _ = side_story.place(side_rect)
            side_story.draw(dev)
        if more_m:
            more_m, _ = main_story.place(main_rect)
            main_story.draw(dev)
        writer.end_page()
    writer.close()
    # Paint the full-height sidebar column beneath the text on every page.
    doc = pymupdf.open(out)
    band_rgb = tuple(int(tpl["band"].lstrip("#")[i:i + 2], 16) / 255 for i in (0, 2, 4))
    for pg in doc:
        h = pg.rect.height
        r = (pymupdf.Rect(0, 0, SIDEBAR_W, h) if lang == "en"
             else pymupdf.Rect(pg.rect.width - SIDEBAR_W, 0, pg.rect.width, h))
        pg.draw_rect(r, color=None, fill=band_rgb, overlay=False)
    try:
        doc.subset_fonts()
    except Exception:
        pass
    doc.save(out + ".s", garbage=4, deflate=True)
    doc.close()
    os.replace(out + ".s", out)
    shutil.rmtree(tmp, ignore_errors=True)


def sample_avatar(out_png, ring_hex="#0f766e"):
    """Original geometric avatar used only for template previews."""
    from PIL import Image, ImageDraw
    size = 320
    im = Image.new("RGB", (size, size), "#cfd8dc")
    dr = ImageDraw.Draw(im)
    dr.ellipse((96, 60, 224, 188), fill="#78909c")      # head
    dr.pieslice((40, 200, 280, 460), 180, 360, fill="#78909c")  # shoulders
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, size, size), fill=255)
    out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    out.paste(im, (0, 0), mask)
    ring = ImageDraw.Draw(out)
    r = tuple(int(ring_hex.lstrip("#")[i:i+2], 16) for i in (0, 2, 4))
    for i in range(6):
        ring.ellipse((i, i, size - 1 - i, size - 1 - i), outline=r)
    out.save(out_png)
