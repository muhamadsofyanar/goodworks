import os, re, json, time, secrets, sqlite3, datetime as dt, uuid, hashlib
from pathlib import Path
from functools import wraps
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote, urlsplit
import requests as http
from flask import (Flask, g, request, session, redirect, render_template, abort,
                   flash, send_from_directory, Response, url_for)
from werkzeug.security import generate_password_hash, check_password_hash
from markdown import markdown as md_lib

BASE = Path(__file__).parent
DATA = Path(os.environ.get("DATA_DIR", str(BASE / "data")))
(DATA / "uploads").mkdir(parents=True, exist_ok=True)
SITE_URL = os.environ.get("SITE_URL", "https://goodworks.biz.id").rstrip("/")
STATUSES = {"live": "Live Project", "completed": "Completed Project",
            "development": "In Development", "experimental": "Experimental",
            "internal": "Internal Product"}
NEEDS = ["Website Development", "Application Development",
         "Business Digitalization", "Maintenance & Support", "Lainnya"]
INQUIRY_STAGES = {
    "new": "Baru", "contacted": "Dihubungi", "proposal": "Penawaran",
    "won": "Deal", "done": "Selesai", "lost": "Tidak lanjut",
}
INVOICE_STATUSES = {"pending": "Menunggu pembayaran", "paid": "Lunas", "void": "Dibatalkan"}
DB_PATH = DATA / "goodworks.db"
app = Flask(__name__)
app.config.update(SECRET_KEY=os.environ["SECRET_KEY"],
    MAX_CONTENT_LENGTH=4 * 1024 * 1024, SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax", SESSION_COOKIE_SECURE=SITE_URL.startswith("https"),
    PERMANENT_SESSION_LIFETIME=7 * 86400)
if len(app.secret_key) < 32 or app.secret_key == "ganti-openssl-rand-hex-32":
    raise RuntimeError("Isi SECRET_KEY acak minimal 32 karakter.")
SCHEMA = """
CREATE TABLE IF NOT EXISTS admins(id INTEGER PRIMARY KEY, username TEXT UNIQUE, pwhash TEXT);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS categories(id INTEGER PRIMARY KEY, name TEXT, slug TEXT UNIQUE, sort INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS projects(id INTEGER PRIMARY KEY, name TEXT, slug TEXT UNIQUE, category_id INTEGER, status TEXT,
 summary TEXT, problem TEXT, solution TEXT, features TEXT, tech TEXT, repo_url TEXT, live_url TEXT, demo_url TEXT, thumb TEXT,
 featured INTEGER DEFAULT 0, published INTEGER DEFAULT 1, sort INTEGER DEFAULT 0, gh_json TEXT, created TEXT, updated TEXT);
CREATE TABLE IF NOT EXISTS services(id INTEGER PRIMARY KEY, title TEXT, slug TEXT UNIQUE, summary TEXT, items TEXT, icon TEXT, sort INTEGER DEFAULT 0, active INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS articles(id INTEGER PRIMARY KEY, title TEXT, slug TEXT UNIQUE, excerpt TEXT, body TEXT, published INTEGER DEFAULT 0, published_at TEXT, created TEXT);
CREATE TABLE IF NOT EXISTS inquiries(id INTEGER PRIMARY KEY, name TEXT, org TEXT, wa TEXT, need TEXT, message TEXT, created TEXT, handled INTEGER DEFAULT 0, stage TEXT NOT NULL DEFAULT 'new');
CREATE TABLE IF NOT EXISTS dp_invoices(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    inquiry_id INTEGER NOT NULL REFERENCES inquiries(id) ON DELETE RESTRICT,
    amount INTEGER NOT NULL CHECK(amount > 0),
    moota_url TEXT NOT NULL UNIQUE,
    status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','paid','void')),
    created TEXT NOT NULL,
    resolved_at TEXT,
    resolved_by TEXT,
    payment_ref TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS one_current_dp ON dp_invoices(inquiry_id) WHERE status IN ('pending','paid');
CREATE UNIQUE INDEX IF NOT EXISTS one_payment_ref ON dp_invoices(payment_ref) WHERE payment_ref IS NOT NULL;
"""
ABOUT_DEFAULT = """**Muhamad Sofyan AR** adalah praktisi pengembangan bisnis dan teknologi digital dengan pengalaman lintas bidang: teknologi informasi, manajemen bisnis, pendidikan, legalitas, dan pengembangan manusia.

Ia membangun website dan aplikasi berbasis kebutuhan bisnis, menjalankan layanan legalitas dan administrasi perusahaan, mengelola bisnis pengembangan manusia dan genetika STIFIn, serta mengembangkan sistem pembelajaran Al-Qur'an.

GoodWorks menjadi representasi kemampuan mengintegrasikan teknologi dengan kebutuhan nyata individu, organisasi, lembaga, dan perusahaan."""
def db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH); g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA journal_mode=WAL")
        g.db.execute("PRAGMA foreign_keys=ON")
    return g.db
@app.teardown_appcontext
def close_db(e=None):
    d = g.pop("db", None)
    if d: d.close()
def init_db():
    con = sqlite3.connect(DB_PATH); con.executescript(SCHEMA)
    with con:
        con.execute("BEGIN IMMEDIATE")
        if "stage" not in {column[1] for column in con.execute("PRAGMA table_info(inquiries)")}:
            con.execute("ALTER TABLE inquiries ADD COLUMN stage TEXT NOT NULL DEFAULT 'new'")
            con.execute("UPDATE inquiries SET stage='done' WHERE handled=1")
    if not con.execute("SELECT 1 FROM admins LIMIT 1").fetchone():
        u = os.environ.get("ADMIN_USERNAME", "admin"); p = os.environ.get("ADMIN_PASSWORD")
        if not p or len(p) < 12 or p == "ganti-min-12-karakter":
            raise RuntimeError("Isi ADMIN_PASSWORD minimal 12 karakter untuk database baru.")
        con.execute("INSERT INTO admins(username,pwhash) VALUES(?,?)", (u, generate_password_hash(p)))
    defaults = {"tagline": "Good Ideas. Great Works. Real Impact.",
        "hero_title": "Turning Ideas into Digital Solutions.",
        "hero_sub": "GoodWorks adalah digital studio yang membantu individu, organisasi, lembaga, dan perusahaan membangun kehadiran digital serta sistem kerja yang lebih efektif melalui teknologi.",
        "whatsapp": "", "email": "", "github_username": os.environ.get("GITHUB_USERNAME", "muhamadsofyanar"),
        "about_md": ABOUT_DEFAULT, "last_sync": ""}
    for k, v in defaults.items(): con.execute("INSERT OR IGNORE INTO settings(key,value) VALUES(?,?)", (k, v))
    con.commit(); con.close()
def S():
    if "S" not in g: g.S = {r["key"]: r["value"] for r in db().execute("SELECT key,value FROM settings")}
    return g.S
def set_setting(k, v):
    db().execute("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (k, v))
    db().commit(); g.pop("S", None)
def slugify(t): return re.sub(r"[^a-z0-9]+", "-", t.lower()).strip("-")[:80] or secrets.token_hex(4)
def unique_slug(t, table, exclude=None):
    s = slugify(t); n = 1
    while True:
        row = db().execute(f"SELECT id FROM {table} WHERE slug=?", (s,)).fetchone()
        if not row or (exclude and row["id"] == exclude): return s
        n += 1; s = f"{slugify(t)}-{n}"
def now(): return dt.datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
def csrf():
    if "csrf" not in session: session["csrf"] = secrets.token_urlsafe(24)
    return session["csrf"]
def check_csrf():
    if not session.get("csrf") or request.form.get("csrf") != session["csrf"]: abort(400, "CSRF tidak valid")
def login_required(f):
    @wraps(f)
    def w(*a, **k):
        if not session.get("admin"): return redirect("/admin/login")
        return f(*a, **k)
    return w
_rl = {}
def rate_ok(key, limit, window):
    t = time.time(); arr = [x for x in _rl.get(key, []) if t - x < window]; arr.append(t); _rl[key] = arr
    return len(arr) <= limit
@app.context_processor
def inject():
    return dict(S=S(), csrf=csrf(), STATUSES=STATUSES, NEEDS=NEEDS, SITE_URL=SITE_URL,
                year=dt.datetime.utcnow().year, cats=db().execute("SELECT * FROM categories ORDER BY sort,name").fetchall())
@app.template_filter("md")
def md_filter(t): return md_lib(t or "", extensions=["extra", "sane_lists"])
@app.template_filter("jload")
def jload(t):
    try: return json.loads(t or "[]")
    except Exception: return []
@app.after_request
def headers(r):
    r.headers["X-Content-Type-Options"] = "nosniff"; r.headers["X-Frame-Options"] = "DENY"
    r.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    r.headers["Content-Security-Policy"] = ("default-src 'self'; img-src 'self' data:; "
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src https://fonts.gstatic.com; script-src 'self'; frame-ancestors 'none'")
    if request.path.startswith("/admin"):
        r.headers["X-Robots-Tag"] = "noindex, nofollow"
        r.headers["Cache-Control"] = "no-store"
    if request.path.startswith(("/static", "/uploads", "/thumb")): r.headers["Cache-Control"] = "public, max-age=604800"
    return r
def seo(title, desc, path, type="website", jsonld=None, image=True):
    full = f"{title} — GoodWorks" if title != "GoodWorks" else "GoodWorks — Digital Studio & Technology Solutions"
    img = SITE_URL + "/og.png" if image and (DATA / "og.png").exists() else None
    return dict(title=full, desc=desc[:160], url=SITE_URL + path, type=type, jsonld=jsonld, image=img)
def org_jsonld():
    return {"@context": "https://schema.org", "@graph": [
        {"@type": "Organization", "name": "GoodWorks", "url": SITE_URL, "slogan": S()["tagline"],
         "founder": {"@type": "Person", "name": "Muhamad Sofyan AR"}, "sameAs": ["https://github.com/" + S()["github_username"]]},
        {"@type": "WebSite", "name": "GoodWorks", "url": SITE_URL}]}
@app.route("/")
def home():
    projects = db().execute("SELECT p.*,c.name cat FROM projects p LEFT JOIN categories c ON c.id=p.category_id WHERE p.published=1 AND p.featured=1 ORDER BY p.sort,p.name LIMIT 6").fetchall()
    services = db().execute("SELECT * FROM services WHERE active=1 ORDER BY sort").fetchall()
    n_live = db().execute("SELECT COUNT(*) n FROM projects WHERE published=1 AND status='live'").fetchone()["n"]
    n_all = db().execute("SELECT COUNT(*) n FROM projects WHERE published=1").fetchone()["n"]
    return render_template("home.html", seo=seo("GoodWorks", S()["tagline"] + " Digital studio: website, aplikasi, dan digitalisasi bisnis.", "/", jsonld=org_jsonld()),
                           projects=projects, services=services, n_live=n_live, n_all=n_all)
@app.route("/services")
def services():
    rows = db().execute("SELECT * FROM services WHERE active=1 ORDER BY sort").fetchall()
    return render_template("services.html", seo=seo("Services", "Layanan GoodWorks: website development, application development, business digitalization, maintenance & support.", "/services"), services=rows)
@app.route("/portfolio")
def portfolio():
    cat = request.args.get("category", ""); status = request.args.get("status", "")
    q = "SELECT p.*,c.name cat,c.slug cat_slug FROM projects p LEFT JOIN categories c ON c.id=p.category_id WHERE p.published=1"; args = []
    if cat: q += " AND c.slug=?"; args.append(cat)
    if status in STATUSES: q += " AND p.status=?"; args.append(status)
    q += " ORDER BY p.featured DESC,p.sort,p.name"
    rows = db().execute(q, args).fetchall()
    return render_template("portfolio.html", seo=seo("Portfolio", "Portofolio karya GoodWorks: website, aplikasi web, solusi bisnis, dan teknologi pendidikan berbasis bukti.", "/portfolio"), projects=rows, cat=cat, status=status)
@app.route("/portfolio/<slug>")
def project(slug):
    p = db().execute("SELECT p.*,c.name cat,c.slug cat_slug FROM projects p LEFT JOIN categories c ON c.id=p.category_id WHERE p.slug=? AND p.published=1", (slug,)).fetchone()
    if not p: abort(404)
    gh = json.loads(p["gh_json"] or "{}")
    jsonld = {"@context": "https://schema.org", "@type": "CreativeWork", "name": p["name"], "description": p["summary"],
              "url": SITE_URL + "/portfolio/" + p["slug"], "creator": {"@type": "Person", "name": "Muhamad Sofyan AR"}, "genre": p["cat"]}
    if p["repo_url"]: jsonld["sameAs"] = p["repo_url"]
    return render_template("project.html", seo=seo(p["name"], p["summary"] or "", "/portfolio/" + slug, "article", jsonld), p=p, gh=gh)
@app.route("/about")
def about():
    jsonld = {"@context": "https://schema.org", "@type": "Person", "name": "Muhamad Sofyan AR",
              "jobTitle": "Digital Product Developer & Business Practitioner", "url": SITE_URL + "/about",
              "sameAs": ["https://github.com/" + S()["github_username"]],
              "knowsAbout": ["Web Development", "Application Development", "Business Digitalization", "LegalTech", "Education Technology"]}
    return render_template("about.html", seo=seo("About", "Profil Muhamad Sofyan AR dan visi GoodWorks: teknologi yang menyelesaikan masalah nyata.", "/about", "profile", jsonld))
@app.route("/insights")
def insights():
    rows = db().execute("SELECT * FROM articles WHERE published=1 ORDER BY published_at DESC").fetchall()
    return render_template("insights.html", seo=seo("Insights", "Catatan teknologi, pengembangan website, aplikasi, dan digitalisasi bisnis dari GoodWorks.", "/insights"), articles=rows)
@app.route("/insights/<slug>")
def article(slug):
    a = db().execute("SELECT * FROM articles WHERE slug=? AND published=1", (slug,)).fetchone()
    if not a: abort(404)
    jsonld = {"@context": "https://schema.org", "@type": "Article", "headline": a["title"], "datePublished": a["published_at"],
              "author": {"@type": "Person", "name": "Muhamad Sofyan AR"}, "url": SITE_URL + "/insights/" + slug}
    return render_template("article.html", seo=seo(a["title"], a["excerpt"] or "", "/insights/" + slug, "article", jsonld), a=a)
NOTIFICATION_CHANNELS = {
    "starsender": ("StarSender", "STARSENDER_API_KEY", (
        ("starsender_to", "Nomor WhatsApp admin", "tel"),
    )),
    "mailketing": ("Mailketing", "MAILKETING_API_TOKEN", (
        ("mailketing_from", "Email pengirim terverifikasi", "email"),
        ("mailketing_to", "Email admin", "email"),
    )),
    "telegram": ("Telegram", "TELEGRAM_BOT_TOKEN", (
        ("telegram_chat_id", "Chat ID admin", "text"),
    )),
}


def send_notification(channel, url, headers, payload, success_key):
    try:
        response = http.post(url, headers=headers, json=payload, timeout=(2, 3),
                             allow_redirects=False)
        if response.ok and response.json().get(success_key) is True:
            return
    except (http.RequestException, ValueError, AttributeError):
        pass
    app.logger.warning("Pengiriman notifikasi inquiry gagal (%s)", channel)


def notify_new_inquiry(inquiry_id):
    settings = S()
    title = f"Inquiry GoodWorks #{inquiry_id}"
    message = f"{title} masuk. Buka {SITE_URL}{url_for('admin_inquiry_act', iid=inquiry_id)}"
    jobs = []
    for channel, (_, token_name, fields) in NOTIFICATION_CHANNELS.items():
        token = os.getenv(token_name, "").strip()
        destinations = [settings.get(key, "") for key, _, _ in fields]
        if not token or not all(destinations):
            continue
        if channel == "starsender":
            jobs.append((channel, "https://api.starsender.online/api/send",
                         {"Authorization": token},
                         {"messageType": "text", "to": destinations[0], "body": message},
                         "success"))
        elif channel == "mailketing":
            jobs.append((channel, "https://api.mailketing.co.id/api/v2/send",
                         {"X-Api-Token": token},
                         {"from_name": "GoodWorks", "from_email": destinations[0],
                          "recipient": destinations[1], "subject": title, "content": message},
                         "success"))
        elif re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", token):
            jobs.append((channel, f"https://api.telegram.org/bot{token}/sendMessage",
                         {}, {"chat_id": destinations[0], "text": message}, "ok"))
        else:
            app.logger.warning("Format TELEGRAM_BOT_TOKEN tidak valid")
    if jobs:
        with ThreadPoolExecutor(max_workers=len(jobs)) as executor:
            for job in jobs:
                executor.submit(send_notification, *job)


@app.route("/contact", methods=["GET", "POST"])
def contact():
    ok = False; wa_link = None; errors = []
    if request.method == "POST":
        check_csrf(); f = request.form
        if f.get("company_website"): abort(400)
        try: elapsed = time.time() - float(f.get("ts", "0"))
        except ValueError: elapsed = 99
        if elapsed < 3: errors.append("Pengiriman terlalu cepat. Coba lagi.")
        if not rate_ok("contact:" + request.remote_addr, 5, 3600): errors.append("Terlalu banyak pengiriman. Coba lagi nanti.")
        name = f.get("name", "").strip(); org = f.get("org", "").strip()
        wa = re.sub(r"[^0-9]", "", f.get("wa", "")); need = f.get("need", ""); msg = f.get("message", "").strip()
        if len(name) < 2: errors.append("Nama wajib diisi.")
        if not (8 <= len(wa) <= 15): errors.append("Nomor WhatsApp tidak valid.")
        if need not in NEEDS: errors.append("Pilih jenis kebutuhan.")
        if len(msg) < 10: errors.append("Deskripsi proyek minimal 10 karakter.")
        if not errors:
            cursor = db().execute(
                "INSERT INTO inquiries(name,org,wa,need,message,created) VALUES(?,?,?,?,?,?)",
                (name, org, wa, need, msg, now()),
            )
            db().commit()
            ok = True
            notify_new_inquiry(cursor.lastrowid)
            if S()["whatsapp"]:
                text = f"Halo GoodWorks, saya {name}" + (f" dari {org}" if org else "") + f". Kebutuhan: {need}. {msg[:300]}"
                wa_link = "https://wa.me/" + re.sub(r"[^0-9]", "", S()["whatsapp"]) + "?text=" + quote(text, safe="")
    return render_template("contact.html", seo=seo("Contact", "Diskusikan ide Anda dengan GoodWorks. Konsultasi website, aplikasi, dan digitalisasi bisnis.", "/contact"), ok=ok, wa_link=wa_link, errors=errors)
@app.route("/thumb/<slug>.svg")
def thumb(slug):
    p = db().execute("SELECT p.name,c.name cat FROM projects p LEFT JOIN categories c ON c.id=p.category_id WHERE p.slug=?", (slug,)).fetchone()
    name = p["name"] if p else slug; words = re.findall(r"[A-Za-z0-9]+", name)
    ini = "".join(w[0] for w in words[:2]).upper() or "GW"
    ac = ["#2E6BFF", "#4F86FF", "#1E4FD8", "#6EA0FF"][int(hashlib.md5(slug.encode()).hexdigest(), 16) % 4]
    cat = (p["cat"] if p else "Project") or "Project"
    grid = "".join(f'<line x1="{x}" y1="0" x2="{x}" y2="500"/>' for x in range(100, 800, 100))
    svg = f"""<svg xmlns="http://www.w3.org/2000/svg" width="800" height="500" viewBox="0 0 800 500"><rect width="800" height="500" fill="#0F172A"/><g stroke="#1E293B" stroke-width="1">{grid}</g><rect x="60" y="330" width="64" height="6" fill="{ac}"/><text x="60" y="300" font-family="Inter,Arial,sans-serif" font-size="150" font-weight="800" fill="#F7F7F5">{ini}</text><text x="60" y="370" font-family="Inter,Arial,sans-serif" font-size="24" fill="#94A3B8">{cat}</text><text x="60" y="440" font-family="Inter,Arial,sans-serif" font-size="20" fill="#64748B">GOODWORKS / PORTFOLIO</text></svg>"""
    return Response(svg, mimetype="image/svg+xml")
@app.route("/uploads/<name>")
def uploads(name): return send_from_directory(DATA / "uploads", name)
@app.route("/og.png")
def og_png():
    if not (DATA / "og.png").exists(): abort(404)
    return send_from_directory(DATA, "og.png")
def make_og():
    try:
        from PIL import Image, ImageDraw, ImageFont
        img = Image.new("RGB", (1200, 630), "#0F172A"); d = ImageDraw.Draw(img)
        try: font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 92)
        except Exception: font = ImageFont.load_default()
        d.text((70, 220), "GOODWORKS.", fill="#F7F7F5", font=font); d.rectangle([70, 360, 190, 368], fill="#2E6BFF")
        d.text((70, 400), "Good Ideas. Great Works. Real Impact.", fill="#94A3B8"); img.save(DATA / "og.png")
    except Exception as e: print("[GoodWorks] OG tidak dibuat:", e)
@app.route("/sitemap.xml")
def sitemap():
    urls = [("/", "daily"), ("/services", "weekly"), ("/portfolio", "weekly"), ("/about", "monthly"), ("/insights", "weekly"), ("/contact", "monthly")]
    urls += [(f"/portfolio/{r['slug']}", "weekly") for r in db().execute("SELECT slug FROM projects WHERE published=1")]
    urls += [(f"/insights/{r['slug']}", "monthly") for r in db().execute("SELECT slug FROM articles WHERE published=1")]
    xml = '<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
    xml += "".join(f"<url><loc>{SITE_URL}{u}</loc><changefreq>{f}</changefreq></url>" for u, f in urls) + "</urlset>"
    return Response(xml, mimetype="application/xml")
@app.route("/robots.txt")
def robots(): return Response(f"User-agent: *\nDisallow: /admin\nSitemap: {SITE_URL}/sitemap.xml\n", mimetype="text/plain")
@app.route("/healthz")
def healthz(): return {"status": "ok"}
@app.errorhandler(404)
def nf(e): return render_template("404.html", seo=seo("Tidak Ditemukan", "Halaman tidak ditemukan.", "/404", image=False)), 404
@app.route("/admin/login", methods=["GET", "POST"])
def admin_login():
    err = None
    if request.method == "POST":
        check_csrf()
        if not rate_ok("login:" + request.remote_addr, 8, 600): err = "Terlalu banyak percobaan. Tunggu 10 menit."
        else:
            row = db().execute("SELECT * FROM admins WHERE username=?", (request.form.get("username", ""),)).fetchone()
            if row and check_password_hash(row["pwhash"], request.form.get("password", "")):
                session.clear(); session["admin"] = row["username"]; session.permanent = True; return redirect("/admin")
            err = "Username atau password salah."
    return render_template("admin/login.html", err=err)
@app.route("/admin/logout", methods=["POST"])
def admin_logout():
    check_csrf(); session.clear(); return redirect("/admin/login")
@app.route("/admin", strict_slashes=False)
@login_required
def admin_dash():
    c = lambda q: db().execute(q).fetchone()["n"]
    stats = dict(projects=c("SELECT COUNT(*) n FROM projects"), live=c("SELECT COUNT(*) n FROM projects WHERE status='live'"),
                 drafts=c("SELECT COUNT(*) n FROM projects WHERE published=0"), articles=c("SELECT COUNT(*) n FROM articles"),
                 inquiries=c("SELECT COUNT(*) n FROM inquiries WHERE handled=0"))
    recent = db().execute("SELECT * FROM inquiries ORDER BY id DESC LIMIT 5").fetchall()
    return render_template("admin/dashboard.html", stats=stats, recent=recent)
def project_from_form(pid=None):
    f = request.form; name = f.get("name", "").strip()
    if not name: abort(400, "Nama wajib")
    cat = db().execute("SELECT id FROM categories WHERE slug=?", (f.get("category", ""),)).fetchone()
    status = f.get("status") if f.get("status") in STATUSES else "development"; thumb = f.get("thumb_current", "")
    file = request.files.get("thumb")
    if file and file.filename:
        ext = file.filename.rsplit(".", 1)[-1].lower(); head = file.stream.read(16); file.stream.seek(0)
        valid = (ext == "png" and head.startswith(b"\x89PNG")) or (ext in ("jpg", "jpeg") and head.startswith(b"\xff\xd8\xff")) or (ext == "webp" and head[:4] == b"RIFF" and head[8:12] == b"WEBP")
        if not valid: abort(400, "Thumbnail harus PNG/JPG/WebP asli")
        fn = uuid.uuid4().hex + "." + ext; file.save(DATA / "uploads" / fn); thumb = fn
    return dict(name=name, slug=unique_slug(f.get("slug") or name, "projects", pid), category_id=cat["id"] if cat else None, status=status,
        summary=f.get("summary", "").strip(), problem=f.get("problem", "").strip(), solution=f.get("solution", "").strip(),
        features=json.dumps([l.strip() for l in f.get("features", "").splitlines() if l.strip()]),
        tech=json.dumps([t.strip() for t in f.get("tech", "").split(",") if t.strip()]),
        repo_url=f.get("repo_url", "").strip(), live_url=f.get("live_url", "").strip(), demo_url=f.get("demo_url", "").strip(), thumb=thumb,
        featured=1 if f.get("featured") else 0, published=1 if f.get("published") else 0, sort=int(f.get("sort") or 0))
@app.route("/admin/projects")
@login_required
def admin_projects():
    rows = db().execute("SELECT p.*,c.name cat FROM projects p LEFT JOIN categories c ON c.id=p.category_id ORDER BY p.updated DESC").fetchall()
    return render_template("admin/projects.html", rows=rows)
@app.route("/admin/projects/new", methods=["GET", "POST"])
@app.route("/admin/projects/<int:pid>", methods=["GET", "POST"])
@login_required
def admin_project(pid=None):
    if request.method == "POST":
        check_csrf(); d = project_from_form(pid)
        if pid:
            db().execute("UPDATE projects SET name=:name,slug=:slug,category_id=:category_id,status=:status,summary=:summary,problem=:problem,solution=:solution,features=:features,tech=:tech,repo_url=:repo_url,live_url=:live_url,demo_url=:demo_url,thumb=:thumb,featured=:featured,published=:published,sort=:sort,updated=:updated WHERE id=:id", {**d, "updated": now(), "id": pid})
        else:
            cols = ",".join(d); ph = ",".join(":" + k for k in d)
            db().execute(f"INSERT INTO projects({cols},created,updated) VALUES({ph},:created,:updated)", {**d, "created": now(), "updated": now()})
        db().commit(); flash("Proyek disimpan."); return redirect("/admin/projects")
    p = db().execute("SELECT * FROM projects WHERE id=?", (pid,)).fetchone() if pid else None
    if pid and not p: abort(404)
    return render_template("admin/project_form.html", p=p)
@app.route("/admin/projects/<int:pid>/delete", methods=["POST"])
@login_required
def admin_project_del(pid):
    check_csrf(); db().execute("DELETE FROM projects WHERE id=?", (pid,)); db().commit(); flash("Proyek dihapus."); return redirect("/admin/projects")
@app.route("/admin/services", methods=["GET", "POST"])
@login_required
def admin_services():
    if request.method == "POST":
        check_csrf(); f = request.form; sid = f.get("id")
        if f.get("action") == "delete": db().execute("DELETE FROM services WHERE id=?", (sid,))
        else:
            d = dict(title=f.get("title", "").strip(), slug=unique_slug(f.get("title", ""), "services", int(sid) if sid else None),
                     summary=f.get("summary", "").strip(), items=json.dumps([l.strip() for l in f.get("items", "").splitlines() if l.strip()]),
                     icon=f.get("icon", "").strip() or "◆", sort=int(f.get("sort") or 0), active=1 if f.get("active") else 0)
            if sid: db().execute("UPDATE services SET title=:title,slug=:slug,summary=:summary,items=:items,icon=:icon,sort=:sort,active=:active WHERE id=:id", {**d, "id": sid})
            else: db().execute("INSERT INTO services(title,slug,summary,items,icon,sort,active) VALUES(:title,:slug,:summary,:items,:icon,:sort,:active)", d)
        db().commit(); flash("Layanan disimpan."); return redirect("/admin/services")
    rows = db().execute("SELECT * FROM services ORDER BY sort").fetchall()
    return render_template("admin/services.html", rows=rows)
@app.route("/admin/articles")
@login_required
def admin_articles():
    return render_template("admin/articles.html", rows=db().execute("SELECT * FROM articles ORDER BY id DESC").fetchall())
@app.route("/admin/articles/new", methods=["GET", "POST"])
@app.route("/admin/articles/<int:aid>", methods=["GET", "POST"])
@login_required
def admin_article(aid=None):
    if request.method == "POST":
        check_csrf(); f = request.form; title = f.get("title", "").strip()
        if not title: abort(400)
        pub = 1 if f.get("published") else 0
        d = dict(title=title, slug=unique_slug(f.get("slug") or title, "articles", aid), excerpt=f.get("excerpt", "").strip(),
                 body=f.get("body", ""), published=pub, published_at=(f.get("published_at") or now()) if pub else None)
        if aid: db().execute("UPDATE articles SET title=:title,slug=:slug,excerpt=:excerpt,body=:body,published=:published,published_at=:published_at WHERE id=:id", {**d, "id": aid})
        else: db().execute("INSERT INTO articles(title,slug,excerpt,body,published,published_at,created) VALUES(:title,:slug,:excerpt,:body,:published,:published_at,:created)", {**d, "created": now()})
        db().commit(); flash("Artikel disimpan."); return redirect("/admin/articles")
    a = db().execute("SELECT * FROM articles WHERE id=?", (aid,)).fetchone() if aid else None
    if aid and not a: abort(404)
    return render_template("admin/article_form.html", a=a)
@app.route("/admin/articles/<int:aid>/delete", methods=["POST"])
@login_required
def admin_article_del(aid):
    check_csrf(); db().execute("DELETE FROM articles WHERE id=?", (aid,)); db().commit(); flash("Artikel dihapus."); return redirect("/admin/articles")
@app.route("/admin/settings", methods=["GET", "POST"])
@login_required
def admin_settings():
    if request.method == "POST":
        check_csrf(); f = request.form; act = f.get("action")
        if act == "site":
            for k in ["tagline", "hero_title", "hero_sub", "whatsapp", "email", "github_username", "about_md"]: set_setting(k, f.get(k, "").strip())
            flash("Pengaturan situs disimpan.")
        elif act == "notifications":
            channel = f.get("channel", "")
            if channel not in NOTIFICATION_CHANNELS:
                abort(400)
            label, _, fields = NOTIFICATION_CHANNELS[channel]
            values = [(key, f.get(key, "").strip()) for key, _, _ in fields]
            if any(len(value) > 254 for _, value in values):
                flash("Tujuan notifikasi terlalu panjang.")
            else:
                update = db()
                with update:
                    update.executemany(
                        "INSERT INTO settings(key,value) VALUES(?,?) "
                        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                        values,
                    )
                flash(f"Pengaturan {label} disimpan.")
        elif act == "cat_add":
            n = f.get("name", "").strip()
            if n: db().execute("INSERT OR IGNORE INTO categories(name,slug,sort) VALUES(?,?,?)", (n, slugify(n), int(f.get("sort") or 0))); db().commit()
        elif act == "cat_del":
            db().execute("UPDATE projects SET category_id=NULL WHERE category_id=?", (f.get("id"),)); db().execute("DELETE FROM categories WHERE id=?", (f.get("id"),)); db().commit()
        elif act == "password":
            np = f.get("new_password", "")
            if len(np) < 12: flash("Password minimal 12 karakter.")
            else: db().execute("UPDATE admins SET pwhash=? WHERE username=?", (generate_password_hash(np), session["admin"])); db().commit(); flash("Password diganti.")
        return redirect("/admin/settings")
    configured = {channel: bool(os.getenv(token, "").strip())
                  for channel, (_, token, _) in NOTIFICATION_CHANNELS.items()}
    return render_template("admin/settings.html", channels=NOTIFICATION_CHANNELS,
                           configured=configured)
@app.route("/admin/inquiries")
@login_required
def admin_inquiries():
    stage = request.args.get("stage", "")
    query = "SELECT * FROM inquiries"
    args = ()
    if stage:
        if stage not in INQUIRY_STAGES:
            abort(400)
        query += " WHERE stage=?"
        args = (stage,)
    rows = db().execute(query + " ORDER BY id DESC", args).fetchall()
    return render_template("admin/inquiries.html", rows=rows, stages=INQUIRY_STAGES,
                           selected_stage=stage)


def moota_link_valid(value):
    if len(value) > 2048 or any(c.isspace() or c == chr(92) or ord(c) < 32 for c in value):
        return False
    try:
        url = urlsplit(value)
        host = url.hostname or ""
        official = any(host == domain or host.endswith("." + domain)
                       for domain in ("moota.co", "mootapay.com"))
        return (url.scheme == "https" and official and url.port in (None, 443)
                and url.username is None and url.password is None
                and bool(url.path.strip("/")) and not url.fragment)
    except ValueError:
        return False


@app.route("/admin/inquiries/<int:iid>", methods=["GET", "POST"])
@login_required
def admin_inquiry_act(iid):
    connection = db()
    inquiry = connection.execute("SELECT * FROM inquiries WHERE id=?", (iid,)).fetchone()
    if inquiry is None:
        abort(404)
    if request.method == "GET":
        invoices = connection.execute(
            "SELECT * FROM dp_invoices WHERE inquiry_id=? ORDER BY id DESC", (iid,)
        ).fetchall()
        return render_template("admin/inquiry.html", inquiry=inquiry, invoices=invoices,
                               stages=INQUIRY_STAGES, invoice_statuses=INVOICE_STATUSES,
                               can_create=inquiry["stage"] == "won"
                               and all(invoice["status"] == "void" for invoice in invoices))

    check_csrf()
    action = request.form.get("action")
    if action == "stage":
        stage = request.form.get("stage")
        if stage not in INQUIRY_STAGES:
            abort(400)
        with connection:
            connection.execute("UPDATE inquiries SET stage=?, handled=? WHERE id=?",
                               (stage, int(stage in ("done", "lost")), iid))
        flash("Status inquiry disimpan.")
    elif action == "delete":
        try:
            with connection:
                connection.execute("DELETE FROM inquiries WHERE id=?", (iid,))
        except sqlite3.IntegrityError:
            flash("Inquiry memiliki riwayat invoice. Ubah status untuk mengarsipkannya.")
        else:
            flash("Inquiry dihapus.")
            return redirect(url_for("admin_inquiries"))
    elif action == "invoice_create":
        amount = request.form.get("amount", "").strip()
        link = request.form.get("moota_url", "").strip()
        if not re.fullmatch(r"[1-9][0-9]{0,11}", amount) or not moota_link_valid(link):
            flash("Isi nominal rupiah tanpa pemisah dan tautan pembayaran HTTPS dari Moota.")
        else:
            try:
                with connection:
                    inserted = connection.execute(
                        "INSERT INTO dp_invoices(inquiry_id,amount,moota_url,created) "
                        "SELECT id,?,?,? FROM inquiries WHERE id=? AND stage='won'",
                        (int(amount), link, now(), iid),
                    ).rowcount
                flash("Invoice DP dicatat." if inserted else "Status inquiry harus Deal.")
            except sqlite3.IntegrityError:
                flash("Tautan sudah tercatat atau inquiry sudah memiliki invoice DP aktif/lunas.")
    elif action in ("invoice_paid", "invoice_void"):
        invoice_id = request.form.get("invoice_id", type=int)
        reference = request.form.get("payment_ref", "").strip()
        if action == "invoice_paid" and not (1 <= len(reference) <= 120):
            flash("Isi referensi transaksi yang sudah diverifikasi di Moota.")
        else:
            try:
                with connection:
                    changed = connection.execute(
                        "UPDATE dp_invoices SET status=?,resolved_at=?,resolved_by=?,payment_ref=? "
                        "WHERE id=? AND inquiry_id=? AND status='pending'",
                        ("paid" if action == "invoice_paid" else "void", now(), session["admin"],
                         reference if action == "invoice_paid" else None, invoice_id, iid),
                    ).rowcount
                flash("Status invoice disimpan." if changed else "Invoice sudah diproses atau tidak tersedia.")
            except sqlite3.IntegrityError:
                flash("Referensi transaksi sudah digunakan pada invoice lain.")
    else:
        abort(400)
    return redirect(url_for("admin_inquiry_act", iid=iid))


def github_sync():
    user = S()["github_username"]
    try:
        r = http.get(f"https://api.github.com/users/{user}/repos?per_page=100&sort=updated", timeout=10, headers={"User-Agent": "goodworks-cms", "Accept": "application/vnd.github+json"})
        if r.status_code != 200: return dict(ok=False, error=f"GitHub API {r.status_code} (rate limit?)")
        repos = r.json()
    except Exception as e: return dict(ok=False, error=str(e)[:120])
    created, updated = [], []; webapp = db().execute("SELECT id FROM categories WHERE slug='web-app'").fetchone()
    for rp in repos:
        if rp.get("fork"): continue
        url = rp.get("html_url", "")
        meta = json.dumps({"pushed_at": rp.get("pushed_at"), "language": rp.get("language"), "stars": rp.get("stargazers_count"), "description": rp.get("description")})
        row = db().execute("SELECT id FROM projects WHERE repo_url=?", (url,)).fetchone()
        if row: db().execute("UPDATE projects SET gh_json=? WHERE id=?", (meta, row["id"])); updated.append(rp["name"])
        else:
            name = rp["name"]
            db().execute("INSERT INTO projects(name,slug,category_id,status,summary,tech,repo_url,published,gh_json,created,updated,features,solution,problem) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                         (name, unique_slug(name, "projects"), webapp["id"] if webapp else None, "development",
                          rp.get("description") or "Diimpor dari GitHub — lengkapi deskripsi manual.",
                          json.dumps([rp["language"]] if rp.get("language") else []), url, 0, meta, now(), now(), "[]", "", ""))
            created.append(name)
    db().commit(); set_setting("last_sync", now())
    return dict(ok=True, created=created, updated=updated, total=len(repos))
@app.route("/admin/github", methods=["GET", "POST"])
@login_required
def admin_github():
    result = None
    if request.method == "POST":
        check_csrf(); result = github_sync(); flash("Sinkronisasi selesai." if result["ok"] else "Sinkronisasi gagal: " + result["error"])
    linked = db().execute("SELECT name,repo_url,gh_json,published FROM projects WHERE repo_url LIKE '%github.com%' ORDER BY name").fetchall()
    return render_template("admin/github.html", result=result, linked=linked)
init_db(); make_og()
if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 8000)), debug=False)