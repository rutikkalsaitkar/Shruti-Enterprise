"""Shruti Enterprises — Flask application, prepared for Render.

The public and admin HTML use the existing API contract. Runtime data belongs
in DATA_DIR, not in the source repository. Set DEMO_MODE=1 for free hosting.
"""
import json
import os
import secrets
import sqlite3
import ssl
import smtplib
import hmac
import time
import re
import threading
import tempfile
from collections import defaultdict, deque
from contextlib import contextmanager
from email.message import EmailMessage
from pathlib import Path

from flask import (
    Flask, request, session, jsonify, send_from_directory,
    redirect, render_template_string, abort, url_for,
)
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.utils import secure_filename

# ---- Deployment and runtime data paths ----
ROOT = Path(__file__).resolve().parent
DATA = Path(os.environ.get("DATA_DIR") or ROOT / "data").resolve()
DATA.mkdir(parents=True, exist_ok=True)
RENDER = os.environ.get("RENDER", "").lower() in ("true", "1")
DEMO_MODE = os.environ.get("DEMO_MODE", "1") == "1"
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "")
SECRET_KEY = os.environ.get("SECRET_KEY", "")
if RENDER and not SECRET_KEY:
    raise RuntimeError("Set SECRET_KEY in the Render Environment settings.")

app = Flask(__name__)
app.secret_key = SECRET_KEY or secrets.token_hex(32)
app.config.update(
    MAX_CONTENT_LENGTH=12 * 1024 * 1024,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=RENDER or os.environ.get("HTTPS") == "1",
)
# Render is the HTTPS reverse proxy. In local development, do not trust headers.
if RENDER:
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1)

ALLOWED_EXT = {".pdf", ".step", ".stp", ".dxf", ".dwg", ".png", ".jpg", ".jpeg"}
SECTIONS = {"about", "services", "infrastructure", "portfolio", "quote", "contact"}
STATUSES = {"New", "In progress", "Closed"}
FIELDS = ("Name", "Company", "Email", "Phone", "Material", "Quantity",
          "Delivery requirements", "Service", "Details")
CONFIG_KEYS = set(json.loads((ROOT / "config.json").read_text(encoding="utf-8")))
CONFIG_LOCK = threading.Lock()
RATE_LOCK = threading.Lock()
RATE_BUCKETS = defaultdict(deque)

# ---- Durable storage helpers: local on free demo, disk mount for paid plan ----
def config():
    path = DATA / "config.json"
    if not path.is_file():
        path = ROOT / "config.json"
    return json.loads(path.read_text(encoding="utf-8"))

@contextmanager
def db():
    connection = sqlite3.connect(DATA / "rfq.db", timeout=10)
    try:
        connection.execute('CREATE TABLE IF NOT EXISTS rfq(id TEXT PRIMARY KEY, payload TEXT, attachment TEXT, status TEXT DEFAULT "New")')
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()

def write_config(value):
    # Atomic replacement avoids partially written JSON during a concurrent read.
    with CONFIG_LOCK:
        fd, name = tempfile.mkstemp(prefix="config-", suffix=".tmp", dir=DATA)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as file:
                json.dump(value, file, ensure_ascii=False, indent=2)
            os.replace(name, DATA / "config.json")
        finally:
            if os.path.exists(name):
                os.unlink(name)

# ---- Basic security for an owner-only demonstration ----
def equal_secret(a, b):
    return hmac.compare_digest(str(a).encode("utf-8"), str(b).encode("utf-8"))

def auth():
    if not session.get("admin"):
        abort(403)

def csrf():
    if not session.get("csrf") or not equal_secret(request.headers.get("X-CSRF", ""), session["csrf"]):
        abort(403)

def rate_limited(kind, limit, seconds):
    """Lightweight per-IP throttle for a single Gunicorn worker.
    A production deployment should also use managed rate limiting/CAPTCHA.
    """
    key = (kind, request.remote_addr or "unknown")
    now = time.monotonic()
    with RATE_LOCK:
        if len(RATE_BUCKETS) > 4096:
            for old_key in list(RATE_BUCKETS):
                q = RATE_BUCKETS[old_key]
                if not q or now - q[-1] > 600:
                    RATE_BUCKETS.pop(old_key, None)
            if len(RATE_BUCKETS) > 4096:
                return True
        q = RATE_BUCKETS[key]
        while q and now - q[0] >= seconds:
            q.popleft()
        if len(q) >= limit:
            return True
        q.append(now)
        return False

@app.after_request
def security_headers(response):
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    if request.path.startswith("/admin") or request.path.startswith("/api"):
        response.headers["Cache-Control"] = "no-store"
    return response

@app.errorhandler(413)
def too_large(_error):
    return jsonify(message="The request exceeds the 12 MB limit."), 413

@app.errorhandler(403)
def forbidden(_error):
    if request.path.startswith("/api/"):
        return jsonify(message="Access denied. Sign in again."), 403
    return "Access denied.", 403

# ---- Public website and health check ----
@app.get("/")
def home():
    return send_from_directory(ROOT, "index.html")

@app.get("/healthz")
def health():
    return jsonify(status="ok")

@app.get("/robots.txt")
def robots():
    if DEMO_MODE:
        return "User-agent: *\nDisallow: /\n", 200, {"Content-Type": "text/plain; charset=utf-8"}
    return "User-agent: *\nDisallow: /admin\nDisallow: /api/\n", 200, {"Content-Type": "text/plain; charset=utf-8"}

@app.get("/<any(style.css,site.js,workshop.png):name>")
def static_file(name):
    return send_from_directory(ROOT, name)

@app.get("/api/config")
def get_config():
    return jsonify({**config(), "demo_mode": DEMO_MODE})

# ---- RFQ storage and optional email. Demo mode never sends SMTP mail. ----
@app.post("/api/enquiry")
def enquiry():
    if rate_limited("rfq", 8, 60):
        return jsonify(message="Too many enquiries. Please wait a minute."), 429
    payload = {k: str(request.form.get(k, ""))[:4000] for k in FIELDS}
    if not all(payload[k].strip() for k in ("Name", "Email", "Phone", "Details")) or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", payload["Email"].strip()):
        return jsonify(message="Please complete required fields with a valid email."), 400
    enquiry_id = secrets.token_hex(12)
    upload = request.files.get("drawing")
    attachment = ""
    raw = b""
    if upload and upload.filename:
        ext = Path(secure_filename(upload.filename)).suffix.lower()
        if ext not in ALLOWED_EXT:
            return jsonify(message="Unsupported file type."), 400
        raw = upload.read(10 * 1024 * 1024 + 1)
        if len(raw) > 10 * 1024 * 1024:
            return jsonify(message="File exceeds 10 MB."), 400
        attachment = enquiry_id + ext
    with db() as con:
        # Bound demo usage so a public demonstration cannot fill its disk easily.
        if DEMO_MODE:
            con.execute("BEGIN IMMEDIATE")
            count = con.execute("SELECT COUNT(*) FROM rfq").fetchone()[0]
            if count >= 100:
                return jsonify(message="Demo enquiry limit reached."), 429
            upload_bytes = sum(p.stat().st_size for p in DATA.iterdir() if p.is_file() and p.suffix.lower() in ALLOWED_EXT)
            if upload_bytes + len(raw) > 60 * 1024 * 1024:
                return jsonify(message="Demo attachment storage limit reached."), 429
        if attachment:
            (DATA / attachment).write_bytes(raw)
        try:
            con.execute("INSERT INTO rfq(id,payload,attachment) VALUES(?,?,?)",
                        (enquiry_id, json.dumps(payload, ensure_ascii=False), attachment))
        except Exception:
            if attachment:
                (DATA / attachment).unlink(missing_ok=True)
            raise
    if not DEMO_MODE and os.environ.get("SMTP_HOST"):
        try:
            message = EmailMessage()
            message["Subject"] = "New Shruti Enterprises RFQ"
            message["From"] = os.environ["SMTP_FROM"]
            message["To"] = config()["email"]
            message.set_content(json.dumps(payload, indent=2, ensure_ascii=False) + "\nReference: " + enquiry_id)
            with smtplib.SMTP_SSL(os.environ["SMTP_HOST"], int(os.environ.get("SMTP_PORT", "465")),
                                  context=ssl.create_default_context(), timeout=10) as smtp:
                smtp.login(os.environ["SMTP_USER"], os.environ["SMTP_PASSWORD"])
                smtp.send_message(message)
        except Exception:
            app.logger.exception("SMTP notification failed; RFQ remains saved")
    prefix = "Demo enquiry saved. " if DEMO_MODE else "Enquiry saved. "
    return jsonify(message=prefix + "Reference: " + enquiry_id)

# ---- Password login; friendly diagnostics replace the old blank error page ----
LOGIN_PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Shruti Enterprises | Admin login</title>
<style>
*{box-sizing:border-box}body{margin:0;min-height:100vh;display:grid;place-items:center;background:#eef3f8;color:#142944;font:15px/1.5 Arial,sans-serif;padding:20px}main{width:min(100%,420px);background:white;border:1px solid #dce5ef;border-radius:14px;padding:32px;box-shadow:0 12px 35px #17325814}.brand{background:#0b2345;color:white;border-radius:8px;width:43px;height:43px;display:grid;place-items:center;font-weight:bold}h1{font-size:25px;margin:22px 0 5px}p{color:#64748b;margin:0 0 22px}label{font-weight:bold;display:block;font-size:13px}input{width:100%;margin:8px 0 18px;padding:13px;border:1px solid #cbd6e2;border-radius:6px;font:inherit}button{width:100%;padding:13px;border:0;background:#194a8c;color:white;border-radius:6px;font-weight:bold;cursor:pointer}a{display:block;margin:18px 0 0;text-align:center;color:#194a8c;text-decoration:none}.message{background:#fff2ed;color:#9c3221;border:1px solid #f4c4b5;padding:10px;border-radius:5px;margin:0 0 15px;font-size:13px}.demo{font-size:12px;color:#68798c;margin:16px 0 0}
</style></head><body><main><div class="brand">SE</div><h1>Website Studio</h1><p>Shruti Enterprises admin access</p>
{% if message %}<div class="message" role="alert">{{ message }}</div>{% endif %}
{% if configured %}<form method="post" action="/admin"><input type="hidden" name="login_token" value="{{ login_token }}">
<label for="password">Admin password</label><input type="password" id="password" name="password" required autocomplete="current-password" autofocus><button>Sign in</button></form>{% endif %}
{% if demo %}<div class="demo">Demo environment: changes and enquiries are temporary.</div>{% endif %}
<a href="/">Return to website</a></main></body></html>"""

def login_page(message="", code=200):
    token = secrets.token_urlsafe(24)
    session["login_token"] = token
    configured = bool(ADMIN_PASSWORD)
    if not configured:
        message = "Admin access is not configured. Set ADMIN_PASSWORD in Render Environment, then restart the service."
    return render_template_string(LOGIN_PAGE, message=message, configured=configured,
                                  login_token=token, demo=DEMO_MODE), code

@app.route("/admin", methods=["GET", "POST"])
def admin():
    if request.method == "POST":
        if not ADMIN_PASSWORD:
            return login_page(code=503)
        if rate_limited("login", 8, 60):
            return login_page("Too many attempts. Wait one minute and try again.", 429)
        login_token = session.get("login_token")
        if not login_token or not equal_secret(request.form.get("login_token", ""), login_token):
            return login_page("This login form expired. Please try again.", 400)
        if not equal_secret(request.form.get("password", ""), ADMIN_PASSWORD):
            return login_page("Incorrect password. Please try again.", 403)
        session.clear()
        session["admin"] = True
        session["csrf"] = secrets.token_hex(24)
        return redirect(url_for("admin"), code=303)
    if not session.get("admin"):
        return login_page()
    return render_template_string((ROOT / "admin.html").read_text(encoding="utf-8"),
                                  token=session["csrf"], demo=DEMO_MODE)

@app.post("/admin/logout")
def logout():
    auth()
    if not equal_secret(request.form.get("csrf", ""), session.get("csrf", "invalid")):
        abort(403)
    session.clear()
    return redirect(url_for("admin"), code=303)

# ---- Admin configuration and enquiries: original API paths preserved ----
def valid_config(d):
    if not isinstance(d, dict) or not CONFIG_KEYS.issubset(d):
        return False
    for key in ("name", "headline", "intro", "address", "email", "phone", "accent",
                "background", "font", "logo", "image", "facilities"):
        if not isinstance(d.get(key), str):
            return False
    if not d["name"].strip() or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", d["email"]):
        return False
    if not re.fullmatch(r"\d{10,15}", d["phone"]):
        return False
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", d["accent"]) or not re.fullmatch(r"#[0-9a-fA-F]{6}", d["background"]):
        return False
    if not isinstance(d["services"], list) or len(d["services"]) > 100 or not all(isinstance(s, str) for s in d["services"]):
        return False
    if not isinstance(d["sections"], list) or not all(isinstance(s, str) and s in SECTIONS for s in d["sections"]):
        return False
    if not isinstance(d["gallery"], list) or len(d["gallery"]) > 100:
        return False
    return all(isinstance(x, dict) and isinstance(x.get("title"), str) and isinstance(x.get("url"), str)
               for x in d["gallery"])

@app.post("/api/admin/config")
def save():
    auth()
    csrf()
    d = request.get_json(silent=True)
    if not valid_config(d):
        return jsonify(message="Invalid website configuration."), 400
    saved = {k: d[k] for k in CONFIG_KEYS}
    # demo_mode always comes from server configuration; clients cannot change it.
    if len(json.dumps(saved, ensure_ascii=False).encode("utf-8")) > 10 * 1024 * 1024:
        return jsonify(message="Saved configuration exceeds 10 MB."), 413
    write_config(saved)
    return jsonify(ok=True)

@app.get("/api/admin/enquiries")
def enquiries():
    auth()
    with db() as con:
        return jsonify([dict(id=i, **json.loads(p), attachment=a, status=s)
                        for i, p, a, s in con.execute("SELECT * FROM rfq ORDER BY rowid DESC")])

@app.post("/api/admin/status")
def status():
    auth()
    csrf()
    d = request.get_json(silent=True)
    if not isinstance(d, dict) or d.get("status") not in STATUSES or not isinstance(d.get("id"), str):
        return jsonify(message="Invalid enquiry status."), 400
    with db() as con:
        cursor = con.execute("UPDATE rfq SET status=? WHERE id=?", (d["status"], d["id"]))
        if not cursor.rowcount:
            return jsonify(message="Enquiry not found."), 404
    return jsonify(ok=True)

@app.get("/admin/drawing/<name>")
def drawing(name):
    auth()
    if not re.fullmatch(r"[0-9a-f]{24}\.[a-z0-9]+", name) or Path(name).suffix.lower() not in ALLOWED_EXT:
        abort(404)
    with db() as con:
        if not con.execute("SELECT 1 FROM rfq WHERE attachment=?", (name,)).fetchone():
            abort(404)
    return send_from_directory(DATA, name, as_attachment=True, mimetype="application/octet-stream")

# Local development uses port 8000. Render runs Gunicorn, not this dev server.
if __name__ == "__main__":
    app.run(host="127.0.0.1", port=int(os.environ.get("PORT", "8000")), debug=False)
