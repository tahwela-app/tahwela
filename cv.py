"""CV maker for Tahwela: form data -> styled PDF via PyMuPDF Story (local fonts, no external services)."""
import os, html, tempfile
import pymupdf

NOTO = "/usr/share/fonts/truetype/noto"
F = {
    "ar": ("NotoNaskhArabic-Regular.ttf", "NotoNaskhArabic-Bold.ttf"),
    "en": ("NotoSans-Regular.ttf", "NotoSans-Bold.ttf"),
}
ACCENT = "#0f766e"

L = {
    "ar": {"summary": "نبذة", "exp": "الخبرة العملية", "edu": "التعليم", "skills": "المهارات", "langs": "اللغات",
           "now": "حتى الآن", "dir": "rtl"},
    "en": {"summary": "Summary", "exp": "Work Experience", "edu": "Education", "skills": "Skills", "langs": "Languages",
           "now": "Present", "dir": "ltr"},
}

def _e(s, n=400):
    return html.escape(str(s or "")[:n])

def _clip(v, n):
    return str(v or "")[:n]

def build_html(d):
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
            head = " · ".join(x for x in (_clip(j.get("title"), 90), _clip(j.get("company"), 90)) if x)
            frm, to = _clip(j.get("from"), 20), _clip(j.get("to"), 20) or t["now"]
            dates = " · ".join(x for x in (frm, to) if x)
            parts.append('<div class="job"><div class="jhead"><b>%s</b> <span class="dates">%s</span></div>' % (_e(head), _e(dates)))
            if j.get("desc"): parts.append("<p>%s</p>" % _e(j.get("desc"), 1200))
            parts.append("</div>")
    edu = (d.get("edu") or [])[:6]
    if edu:
        parts.append("<h2>%s</h2>" % t["edu"])
        for j in edu:
            line = " · ".join(x for x in (_clip(j.get("degree"), 90), _clip(j.get("school"), 90)) if x)
            yr = _clip(j.get("year"), 20)
            parts.append('<div class="job"><div class="jhead"><b>%s</b> <span class="dates">%s</span></div></div>' % (_e(line), _e(yr)))
    skills = [s.strip()[:40] for s in str(d.get("skills") or "").replace("،", ",").split(",") if s.strip()][:25]
    if skills: parts.append("<h2>%s</h2><p>%s</p>" % (t["skills"], _e(" · ".join(skills), 800)))
    langs = [s.strip()[:40] for s in str(d.get("langs") or "").replace("،", ",").split(",") if s.strip()][:10]
    if langs: parts.append("<h2>%s</h2><p>%s</p>" % (t["langs"], _e(" · ".join(langs), 400)))
    return '<div dir="%s">%s</div>' % (t["dir"], "".join(parts)), lang

def cv_pdf(d, out):
    body, lang = build_html(d)
    reg, bold = F[lang]
    css = """
    @font-face {font-family: cv; src: url(%s);}
    @font-face {font-family: cv; font-weight: bold; src: url(%s);}
    * {font-family: cv; font-size: 10.5pt; color: #1f2937; line-height: 1.45;}
    h1 {font-size: 22pt; color: %s; margin: 0 0 2pt 0;}
    .role {font-size: 13pt; color: #374151; margin-bottom: 3pt;}
    .contact {font-size: 9.5pt; color: #6b7280; margin-bottom: 8pt;}
    h2 {font-size: 12.5pt; color: %s; border-bottom: 1.2pt solid %s; padding-bottom: 2pt; margin: 12pt 0 5pt 0;}
    p {margin: 2pt 0;}
    .job {margin-bottom: 6pt;}
    .jhead {margin-bottom: 1pt;}
    .dates {color: #6b7280; font-size: 9.5pt;}
    """ % (reg, bold, ACCENT, ACCENT, ACCENT)
    arch = pymupdf.Archive(NOTO)
    story = pymupdf.Story(html=body, user_css=css, archive=arch)
    W, Hh = pymupdf.paper_size("a4")
    M = 56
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
    doc.saveIncr() if False else doc.save(out + ".s", garbage=4, deflate=True)
    doc.close()
    os.replace(out + ".s", out)
