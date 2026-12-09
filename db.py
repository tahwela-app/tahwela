"""Accounts + storage for Tahwela on Neon Postgres.

Everything here is a no-op (accounts disabled) when DATABASE_URL is unset,
so the app still runs standalone without a database.
Passwords: pbkdf2_hmac sha256, 260k iterations, per-user salt, stored as salt$hash.
"""
import os, re, json, hashlib, hmac, secrets, contextlib

ITERS = 260000
CV_LIMIT = 10
DAILY_CAP = 200
EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,150}\.[^@\s]{2,24}$")


def enabled():
    return bool(os.environ.get("DATABASE_URL"))


def _conn():
    import psycopg2
    return psycopg2.connect(os.environ["DATABASE_URL"], connect_timeout=8)


def _q(fn):
    with contextlib.closing(_conn()) as c:
        with c:
            with c.cursor() as cur:
                return fn(cur)


def init():
    if not enabled():
        return False

    def go(cur):
        cur.execute("""CREATE TABLE IF NOT EXISTS users(
            id BIGSERIAL PRIMARY KEY,
            email TEXT UNIQUE NOT NULL,
            name TEXT NOT NULL,
            pass_hash TEXT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now())""")
        cur.execute("""CREATE TABLE IF NOT EXISTS cvs(
            id BIGSERIAL PRIMARY KEY,
            user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            name TEXT NOT NULL,
            lang TEXT NOT NULL,
            data JSONB NOT NULL,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now())""")
        cur.execute("""CREATE TABLE IF NOT EXISTS history(
            id BIGSERIAL PRIMARY KEY,
            user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            tool TEXT NOT NULL,
            filename TEXT,
            orig_size BIGINT,
            new_size BIGINT,
            ts TIMESTAMPTZ NOT NULL DEFAULT now())""")

    _q(go)
    return True


def _hash(pw, salt=None):
    salt = salt or secrets.token_hex(16)
    h = hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), ITERS).hex()
    return salt + "$" + h


def _check(pw, stored):
    try:
        salt, h = stored.split("$", 1)
    except ValueError:
        return False
    return hmac.compare_digest(_hash(pw, salt).split("$", 1)[1], h)


def create_user(email, name, pw):
    """-> (user_id, name, error_code|None)"""
    email = (email or "").strip().lower()[:190]
    name = (name or "").strip()[:90] or email.split("@")[0]
    if not EMAIL.match(email):
        return None, None, "bad"
    if len(pw or "") < 8 or len(pw) > 200:
        return None, None, "short"
    try:
        uid = _q(lambda cur: cur.execute(
            "INSERT INTO users(email,name,pass_hash) VALUES(%s,%s,%s) RETURNING id",
            (email, name, _hash(pw))) or cur.fetchone()[0])
        return uid, name, None
    except Exception as e:
        if "unique" in str(e).lower() or "duplicate" in str(e).lower():
            return None, None, "taken"
        raise


def verify(email, pw):
    """-> (user_id, name, email) or None"""
    email = (email or "").strip().lower()[:190]

    def go(cur):
        cur.execute("SELECT id, pass_hash, name FROM users WHERE email=%s", (email,))
        return cur.fetchone()

    row = _q(go)
    if not row or not _check(pw or "", row[1]):
        return None
    return row[0], row[2], email


def save_cv(uid, name, lang, data):
    """-> cv_id, or 'full' when the user already has CV_LIMIT saved."""
    name = (name or "CV").strip()[:90] or "CV"
    lang = "ar" if lang == "ar" else "en"
    blob = json.dumps(data, ensure_ascii=False)
    if len(blob) > 60000:
        raise ValueError("big")

    def go(cur):
        cur.execute("SELECT count(*) FROM cvs WHERE user_id=%s", (uid,))
        if cur.fetchone()[0] >= CV_LIMIT:
            return "full"
        cur.execute(
            "INSERT INTO cvs(user_id,name,lang,data) VALUES(%s,%s,%s,%s) RETURNING id",
            (uid, name, lang, blob))
        return cur.fetchone()[0]

    return _q(go)


def list_cvs(uid):
    def go(cur):
        cur.execute(
            "SELECT id, name, lang, updated_at FROM cvs WHERE user_id=%s ORDER BY updated_at DESC",
            (uid,))
        return cur.fetchall()

    return [{"id": r[0], "name": r[1], "lang": r[2], "updated": r[3].isoformat()}
            for r in _q(go)]


def get_cv(uid, cv_id):
    def go(cur):
        cur.execute("SELECT data FROM cvs WHERE id=%s AND user_id=%s", (cv_id, uid))
        r = cur.fetchone()
        return r[0] if r else None

    return _q(go)


def delete_cv(uid, cv_id):
    def go(cur):
        cur.execute("DELETE FROM cvs WHERE id=%s AND user_id=%s", (cv_id, uid))
        return cur.rowcount

    return _q(go)


def over_cap(uid):
    def go(cur):
        cur.execute(
            "SELECT count(*) FROM history WHERE user_id=%s AND ts > now() - interval '1 day'",
            (uid,))
        return cur.fetchone()[0] >= DAILY_CAP

    return _q(go)


def log(uid, tool, filename=None, orig=None, new=None):
    def go(cur):
        cur.execute(
            "INSERT INTO history(user_id,tool,filename,orig_size,new_size) VALUES(%s,%s,%s,%s,%s)",
            (uid, tool[:40], (filename or "")[:190] or None, orig, new))

    try:
        _q(go)
    except Exception:
        pass  # history must never break a conversion


def list_history(uid, n=50):
    def go(cur):
        cur.execute(
            "SELECT tool, filename, orig_size, new_size, ts FROM history WHERE user_id=%s ORDER BY ts DESC LIMIT %s",
            (uid, n))
        return cur.fetchall()

    return [{"tool": r[0], "filename": r[1], "orig": r[2], "new": r[3], "ts": r[4].isoformat()}
            for r in _q(go)]


def export_user(uid):
    def go(cur):
        cur.execute("SELECT email, name, created_at FROM users WHERE id=%s", (uid,))
        u = cur.fetchone()
        cur.execute("SELECT name, lang, data, updated_at FROM cvs WHERE user_id=%s", (uid,))
        cvs = cur.fetchall()
        cur.execute(
            "SELECT tool, filename, orig_size, new_size, ts FROM history WHERE user_id=%s ORDER BY ts DESC",
            (uid,))
        hist = cur.fetchall()
        return u, cvs, hist

    u, cvs, hist = _q(go)
    return {
        "email": u[0], "name": u[1], "created_at": u[2].isoformat(),
        "cvs": [{"name": c[0], "lang": c[1], "data": c[2], "updated_at": c[3].isoformat()} for c in cvs],
        "history": [{"tool": h[0], "filename": h[1], "orig": h[2], "new": h[3], "ts": h[4].isoformat()} for h in hist],
    }
