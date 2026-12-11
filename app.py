"""Эрхээ мэдье: хууль зүйн боловсролын веб сайт (Flask + SQLite).

Ажиллуулах:  python app.py     ->  http://127.0.0.1:5000
Өгөгдлийн сан: MySQL (`.env` файлд тохируулна). DB_ENGINE=sqlite гэвэл SQLite ашиглана.
Admin нэвтрэх (анх удаа):  admin@erhee.mn  /  admin123   (нэвтэрмэгц нууц үгээ соль!)
AI зөвлөх: ANTHROPIC_API_KEY тохируулбал Claude ашиглана, үгүй бол сайтын материалаас хариулна.
"""
import json
import os
import re
import secrets
import sys
import time
import urllib.request
from datetime import datetime
from functools import wraps

from flask import (Flask, abort, flash, g, jsonify, redirect, render_template,
                   request, session, url_for)
from markupsafe import Markup, escape
from werkzeug.security import check_password_hash, generate_password_hash

import db as database
from db import BASE_DIR, IntegrityError
from seed_data import QUESTIONS, TOPICS

ADMIN_EMAIL = os.environ.get("ADMIN_EMAIL", "admin@erhee.mn").strip().lower()
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "admin123")
DEFAULT_ADMIN_PASSWORD = "admin123"

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

app = Flask(__name__)


def _load_secret_key():
    """SECRET_KEY орчны хувьсагчаас, эсвэл анх удаа үүсгээд secret.key файлд хадгална."""
    key = os.environ.get("SECRET_KEY")
    if key:
        return key
    path = os.path.join(BASE_DIR, "secret.key")
    try:
        with open(path, "r", encoding="utf-8") as f:
            return f.read().strip()
    except FileNotFoundError:
        key = secrets.token_hex(32)
        with open(path, "w", encoding="utf-8") as f:
            f.write(key)
        return key


app.secret_key = _load_secret_key()
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax")


# ====================== Өгөгдлийн сан ======================
def get_db():
    if "db" not in g:
        g.db = database.Conn()
    return g.db


@app.teardown_appcontext
def close_db(_exc):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def init_db():
    database.ensure_database()
    db = database.Conn()
    with db:
        database.create_schema(db)

        moved = database.import_legacy_users(db)
        if moved:
            print(f"[INFO] Хуучин users.db-ээс {moved} хэрэглэгч MySQL рүү зөөгдлөө.")

        # Анхны admin
        if not db.execute("SELECT 1 FROM users WHERE role = 'admin'").fetchone():
            existing = db.execute("SELECT id FROM users WHERE email = ?", (ADMIN_EMAIL,)).fetchone()
            if existing:
                db.execute("UPDATE users SET role = 'admin' WHERE id = ?", (existing["id"],))
            else:
                db.execute(
                    "INSERT INTO users (name, email, password, role, created_at) VALUES (?, ?, ?, 'admin', ?)",
                    ("Админ", ADMIN_EMAIL, generate_password_hash(ADMIN_PASSWORD), now()),
                )
            print(f"[INFO] Admin бүртгэл үүслээ: {ADMIN_EMAIL}")

        # Анхны агуулга
        if not db.execute("SELECT 1 FROM topics").fetchone():
            for t in TOPICS:
                db.execute(
                    "INSERT INTO topics (title, category, icon, summary, body, created_at) VALUES (?,?,?,?,?,?)",
                    (t["title"], t["category"], t["icon"], t["summary"], t["body"], now()),
                )
        if not db.execute("SELECT 1 FROM questions").fetchone():
            for q in QUESTIONS:
                db.execute(
                    "INSERT INTO questions (text, options, correct, explanation) VALUES (?,?,?,?)",
                    (q["text"], json.dumps(q["options"], ensure_ascii=False), q["correct"], q["explanation"]),
                )
    db.close()


init_db()


# ====================== Нэвтрэлт, аюулгүй байдал ======================
@app.before_request
def load_user():
    g.user = None
    if request.endpoint == "static":
        return
    uid = session.get("user_id")
    if uid:
        g.user = get_db().execute(
            "SELECT id, name, email, role FROM users WHERE id = ?", (uid,)
        ).fetchone()
        if g.user is None:      # хэрэглэгчийг устгасан бол сешнийг цэвэрлэнэ
            session.clear()


@app.before_request
def csrf_protect():
    if request.method == "POST":
        sent = request.form.get("csrf_token") or request.headers.get("X-CSRF-Token", "")
        token = session.get("csrf", "")
        if not token or not secrets.compare_digest(token, sent):
            abort(400)


@app.context_processor
def inject_globals():
    if "csrf" not in session:
        session["csrf"] = secrets.token_hex(16)
    return {"csrf_token": session["csrf"], "current_user": g.get("user")}


def login_required(view):
    @wraps(view)
    def wrapped(*a, **kw):
        if g.user is None:
            flash("Энэ хэсгийг үзэхийн тулд эхлээд нэвтэрнэ үү.", "error")
            return redirect(url_for("login", next=request.path))
        return view(*a, **kw)
    return wrapped


def admin_required(view):
    @wraps(view)
    def wrapped(*a, **kw):
        if g.user is None:
            return redirect(url_for("login", next=request.path))
        if g.user["role"] != "admin":
            abort(403)
        return view(*a, **kw)
    return wrapped


# Энгийн хязгаарлагч (brute force болон AI-ийн хэт олон хүсэлтээс сэргийлнэ)
_hits = {}


def rate_limited(key, limit, window):
    t = time.time()
    hits = [x for x in _hits.get(key, []) if t - x < window]
    if len(hits) >= limit:
        _hits[key] = hits
        return True
    hits.append(t)
    _hits[key] = hits
    return False


def safe_next(target):
    if target and target.startswith("/") and not target.startswith("//") and "\\" not in target:
        return target
    return None


# ====================== Template filter ======================
@app.template_filter("rich")
def rich(text):
    """Энгийн текстийг HTML болгоно: хоосон мөрөөр догол, '## ' гарчиг, '- ' жагсаалт, '1. ' дугаарласан жагсаалт."""
    out = []
    for block in re.split(r"\n\s*\n", (text or "").strip()):
        lines = [l.strip() for l in block.split("\n") if l.strip()]
        if not lines:
            continue
        i = 0
        while i < len(lines):
            line = lines[i]
            if line.startswith("## "):
                out.append(f"<h3>{escape(line[3:])}</h3>")
                i += 1
            elif line.startswith("- "):
                items = []
                while i < len(lines) and lines[i].startswith("- "):
                    items.append(f"<li>{escape(lines[i][2:])}</li>")
                    i += 1
                out.append("<ul>" + "".join(items) + "</ul>")
            elif re.match(r"^\d+\.\s", line):
                items = []
                while i < len(lines) and re.match(r"^\d+\.\s", lines[i]):
                    items.append(f"<li>{escape(re.sub(r'^\d+\.\s', '', lines[i]))}</li>")
                    i += 1
                out.append("<ol>" + "".join(items) + "</ol>")
            else:
                para = []
                while i < len(lines) and not lines[i].startswith(("## ", "- ")) and not re.match(r"^\d+\.\s", lines[i]):
                    para.append(str(escape(lines[i])))
                    i += 1
                out.append("<p>" + "<br>".join(para) + "</p>")
    return Markup("".join(out))


@app.template_filter("fromjson")
def fromjson(s):
    return json.loads(s)


# ====================== Нийтийн хуудсууд ======================
@app.route("/")
def home():
    db = get_db()
    topics = db.execute("SELECT * FROM topics ORDER BY id LIMIT 4").fetchall()
    stats = {
        "topics": db.execute("SELECT COUNT(*) FROM topics").fetchone()[0],
        "questions": db.execute("SELECT COUNT(*) FROM questions").fetchone()[0],
        "users": db.execute("SELECT COUNT(*) FROM users").fetchone()[0],
    }
    return render_template("index.html", topics=topics, stats=stats)


@app.route("/about")
def about():
    return render_template("about.html")


@app.route("/knowledge")
def knowledge():
    q = request.args.get("q", "").strip()
    cat = request.args.get("cat", "").strip()
    db = get_db()
    sql, params = "SELECT * FROM topics WHERE 1=1", []
    if q:
        sql += " AND (title LIKE ? OR summary LIKE ? OR body LIKE ?)"
        params += [f"%{q}%"] * 3
    if cat:
        sql += " AND category = ?"
        params.append(cat)
    topics = db.execute(sql + " ORDER BY id", params).fetchall()
    cats = [r[0] for r in db.execute("SELECT DISTINCT category FROM topics ORDER BY category")]
    return render_template("knowledge.html", topics=topics, cats=cats, q=q, cat=cat)


@app.route("/knowledge/<int:topic_id>")
def topic_detail(topic_id):
    db = get_db()
    topic = db.execute("SELECT * FROM topics WHERE id = ?", (topic_id,)).fetchone()
    if topic is None:
        abort(404)
    related = db.execute(
        "SELECT id, title, icon FROM topics WHERE id != ? ORDER BY (category = ?) DESC, id LIMIT 3",
        (topic_id, topic["category"]),
    ).fetchall()
    return render_template("topic.html", topic=topic, related=related)


# ====================== Бүртгүүлэх / Нэвтрэх / Гарах ======================
@app.route("/register", methods=["GET", "POST"])
def register():
    if g.user:
        return redirect(url_for("home"))
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        error = None
        if not (2 <= len(name) <= 60):
            error = "Нэр 2-60 тэмдэгттэй байх ёстой."
        elif not EMAIL_RE.match(email) or len(email) > 120:
            error = "И-мэйл хаяг буруу байна."
        elif len(password) < 6:
            error = "Нууц үг дор хаяж 6 тэмдэгттэй байх ёстой."
        if error:
            flash(error, "error")
            return render_template("register.html", name=name, email=email)

        try:
            with get_db() as db:
                db.execute(
                    "INSERT INTO users (name, email, password, role, created_at) VALUES (?,?,?,'user',?)",
                    (name, email, generate_password_hash(password), now()),
                )
        except IntegrityError:
            flash("Энэ и-мэйл бүртгэлтэй байна.", "error")
            return render_template("register.html", name=name, email=email)

        flash("Амжилттай бүртгэгдлээ. Одоо нэвтэрнэ үү.", "success")
        return redirect(url_for("login"))
    return render_template("register.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if g.user:
        return redirect(url_for("home"))
    next_url = safe_next(request.values.get("next"))
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        if rate_limited(f"login:{request.remote_addr}:{email}", 8, 600):
            flash("Хэт олон оролдлого хийлээ. 10 минутын дараа дахин оролдоно уу.", "error")
            return render_template("login.html", next=next_url, email=email)

        user = get_db().execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
        if user and check_password_hash(user["password"], password):
            session.clear()                      # сешн дахин үүсгэнэ
            session["user_id"] = user["id"]
            session["csrf"] = secrets.token_hex(16)
            if user["role"] == "admin":
                return redirect(next_url or url_for("admin_dashboard"))
            return redirect(next_url or url_for("home"))

        flash("И-мэйл эсвэл нууц үг буруу байна.", "error")
        return render_template("login.html", next=next_url, email=email)
    return render_template("login.html", next=next_url)


@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    flash("Та системээс гарлаа.", "success")
    return redirect(url_for("home"))


# ====================== Тест ======================
def all_questions():
    rows = get_db().execute("SELECT * FROM questions ORDER BY id").fetchall()
    return [dict(r, options=json.loads(r["options"])) for r in rows]


@app.route("/quiz", methods=["GET", "POST"])
@login_required
def quiz():
    questions = all_questions()
    if request.method == "POST":
        review, score = [], 0
        for q in questions:
            raw = request.form.get(f"q{q['id']}")
            chosen = int(raw) if raw is not None and raw.isdigit() and int(raw) < len(q["options"]) else None
            ok = chosen == q["correct"]
            score += ok
            review.append({"q": q, "chosen": chosen, "ok": ok})
        total = len(questions)
        with get_db() as db:
            db.execute(
                "INSERT INTO results (user_id, score, total, created_at) VALUES (?,?,?,?)",
                (g.user["id"], score, total, now()),
            )
        return render_template("quiz_result.html", review=review, score=score, total=total)
    return render_template("quiz.html", questions=questions)


# ====================== Профайл ======================
@app.route("/profile")
@login_required
def profile():
    results = get_db().execute(
        "SELECT * FROM results WHERE user_id = ? ORDER BY id DESC LIMIT 20", (g.user["id"],)
    ).fetchall()
    best = max((r["score"] * 100 // r["total"] for r in results if r["total"]), default=None)
    return render_template("profile.html", results=results, best=best)


@app.route("/profile/password", methods=["POST"])
@login_required
def change_password():
    db = get_db()
    row = db.execute("SELECT password FROM users WHERE id = ?", (g.user["id"],)).fetchone()
    current = request.form.get("current", "")
    new = request.form.get("new", "")
    if not check_password_hash(row["password"], current):
        flash("Одоогийн нууц үг буруу байна.", "error")
    elif len(new) < 6:
        flash("Шинэ нууц үг дор хаяж 6 тэмдэгттэй байх ёстой.", "error")
    else:
        with db:
            db.execute("UPDATE users SET password = ? WHERE id = ?", (generate_password_hash(new), g.user["id"]))
        flash("Нууц үг амжилттай солигдлоо.", "success")
    return redirect(url_for("profile"))


# ====================== AI зөвлөх ======================
HELP_LINE = ("Хэрэв аюулд байгаа бол яг одоо 102 (цагдаа), 103 (түргэн тусламж) эсвэл "
             "хүүхдийн тусламжийн 108 (үнэгүй, 24/7) руу залгаарай. Итгэдэг том хүнд заавал хэл.")
DANGER_WORDS = ("зодс", "зодо", "зодуул", "цохи", "хүчирх", "хүчиндэ", "хүчээр", "дарамт", "айлга", "айж", "заналх",
                "амиа", "үхмээр", "дээрэл", "мөлж", "сүрдүүл")

SYSTEM_PROMPT = (
    "Чи бол «Эрхээ мэдье» вэб сайтын хууль зүйн боловсролын AI туслах. Хэрэглэгчид нь Монгол Улсын өсвөр насны хүүхдүүд. "
    "Монгол хэлээр, энгийн, найрсаг, ойлгомжтой, товч (хамгийн ихдээ 150-200 үг) хариул. "
    "Чи хуульч биш: ерөнхий боловсролын мэдээлэл өгнө, тодорхой хэргийн хууль зүйн дүгнэлт, шийдвэр өгөхгүй. "
    "Хуулийн зүйл, заалтын дугаар, торгууль, насны хязгаарыг мэдэхгүй бол зохиож хэлэхгүй; албан ёсны эх сурвалж legalinfo.mn-ийг заа. "
    "Хэрэглэгч аюулд байгаа, хүчирхийлэлд өртсөн, айж байна гэвэл эхлээд тайвшруулж, 102 (цагдаа), 103 (түргэн тусламж), "
    "108 (хүүхдийн тусламжийн утас) болон итгэдэг том хүнд хэлэхийг зөвлө. "
    "Хууль зөрчих, бусдыг хохироох аргыг заахгүй. Хууль зүйтэй хамааралгүй асуултад нэг өгүүлбэрээр татгалзаж, сэдэв рүү нь эргүүл. "
    "Доорх «сайтын материал»-ыг эх сурвалж болгон ашигла."
)


def stems(text):
    """Монгол хэл залгавартай тул үгийн эхний 4 үсгээр ойролцоо тааруулна."""
    words = re.findall(r"[\w]+", (text or "").lower())
    return {w[:4] for w in words if len(w) >= 3}


def retrieve(message, k=3):
    wanted = stems(message)
    if not wanted:
        return []
    scored = []
    for t in get_db().execute("SELECT * FROM topics").fetchall():
        title_s = stems(t["title"] + " " + t["category"])
        body_s = stems(t["summary"] + " " + t["body"])
        score = 3 * len(wanted & title_s) + len(wanted & body_s)
        if score:
            scored.append((score, t))
    scored.sort(key=lambda x: -x[0])
    return [t for _, t in scored[:k]]


def clean_history(history):
    msgs = []
    for m in history[-6:] if isinstance(history, list) else []:
        if isinstance(m, dict) and m.get("role") in ("user", "assistant") and isinstance(m.get("content"), str):
            content = m["content"].strip()[:1500]
            if not content:
                continue
            if msgs and msgs[-1]["role"] == m["role"]:
                msgs[-1] = {"role": m["role"], "content": content}
            else:
                msgs.append({"role": m["role"], "content": content})
    while msgs and msgs[0]["role"] != "user":
        msgs.pop(0)
    return msgs


def call_claude(message, history, topics):
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        return None
    context = "\n\n".join(f"### {t['title']}\n{t['summary']}\n{t['body']}" for t in topics) or "(тохирох материал олдсонгүй)"
    msgs = clean_history(history)
    if msgs and msgs[-1]["role"] == "user":
        msgs.pop()
    msgs.append({"role": "user", "content": message})
    body = json.dumps({
        "model": os.environ.get("AI_MODEL", "claude-sonnet-5-5"),
        "max_tokens": 800,
        "system": SYSTEM_PROMPT + "\n\nСайтын материал:\n" + context,
        "messages": msgs,
    }).encode("utf-8")
    req = urllib.request.Request(
        "https://api.anthropic.com/v1/messages", data=body, method="POST",
        headers={"content-type": "application/json", "x-api-key": key, "anthropic-version": "2023-06-01"},
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.load(resp)
        text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text").strip()
        return text or None
    except Exception:                       # сүлжээ, түлхүүр, лимитийн алдаа: дотоод хариулт руу шилжинэ
        app.logger.exception("AI дуудлага амжилтгүй")
        return None


def local_answer(topics):
    if not topics:
        return ("Энэ асуултад яг тохирох материал сайтаас олдсонгүй. Асуултаа өөрөөр, жишээ нь «цахим дээрэлхэлт», "
                "«хүүхдийн эрх», «нууц үг» гэх мэт түлхүүр үгээр асуугаад үзээрэй. "
                "Албан ёсны хуулийг legalinfo.mn сайтаас шалгаж болно.")
    t = topics[0]
    paras = [p.strip() for p in re.split(r"\n\s*\n", t["body"]) if p.strip() and not p.startswith("## ")]
    return f"«{t['title']}» сэдвээс: {t['summary']}\n\n" + "\n\n".join(paras[:2])


@app.route("/ai")
@login_required
def ai_page():
    return render_template("ai.html", live=bool(os.environ.get("ANTHROPIC_API_KEY")))


@app.route("/api/ai", methods=["POST"])
@login_required
def ai_api():
    if rate_limited(f"ai:{g.user['id']}", 15, 60):
        return jsonify(error="Хэт олон асуулт. Нэг минут хүлээгээд дахин оролдоно уу."), 429
    data = request.get_json(silent=True) or {}
    message = str(data.get("message", "")).strip()
    if not message:
        return jsonify(error="Асуултаа бичнэ үү."), 400
    if len(message) > 800:
        return jsonify(error="Асуулт хэт урт байна (800 тэмдэгтээс бага байх ёстой)."), 400

    topics = retrieve(message)
    reply = call_claude(message, data.get("history", []), topics)
    mode = "ai"
    if reply is None:
        reply, mode = local_answer(topics), "local"
    if any(w in message.lower() for w in DANGER_WORDS):
        reply = "⚠️ " + HELP_LINE + "\n\n" + reply
    return jsonify(
        reply=reply, mode=mode,
        links=[{"title": t["title"], "url": url_for("topic_detail", topic_id=t["id"])} for t in topics],
    )


# ====================== Admin ======================
@app.route("/admin")
@admin_required
def admin_dashboard():
    db = get_db()
    stats = {
        "users": db.execute("SELECT COUNT(*) FROM users").fetchone()[0],
        "topics": db.execute("SELECT COUNT(*) FROM topics").fetchone()[0],
        "questions": db.execute("SELECT COUNT(*) FROM questions").fetchone()[0],
        "attempts": db.execute("SELECT COUNT(*) FROM results").fetchone()[0],
    }
    avg = db.execute("SELECT AVG(score * 100.0 / total) FROM results WHERE total > 0").fetchone()[0]
    avg = float(avg) if avg is not None else None
    recent = db.execute(
        "SELECT r.*, u.name FROM results r JOIN users u ON u.id = r.user_id ORDER BY r.id DESC LIMIT 6"
    ).fetchall()
    admin = db.execute("SELECT password FROM users WHERE id = ?", (g.user["id"],)).fetchone()
    default_pw = check_password_hash(admin["password"], DEFAULT_ADMIN_PASSWORD)
    return render_template("admin/dashboard.html", stats=stats, avg=avg, recent=recent, default_pw=default_pw)


@app.route("/admin/users")
@admin_required
def admin_users():
    users = get_db().execute("""
        SELECT u.id, u.name, u.email, u.role, u.created_at,
               (SELECT COUNT(*) FROM results r WHERE r.user_id = u.id) AS attempts
        FROM users u ORDER BY u.id
    """).fetchall()
    return render_template("admin/users.html", users=users)


@app.route("/admin/users/<int:uid>/role", methods=["POST"])
@admin_required
def admin_user_role(uid):
    role = request.form.get("role")
    if role not in ("admin", "user"):
        abort(400)
    if uid == g.user["id"]:
        flash("Өөрийн эрхийг өөрчлөх боломжгүй.", "error")
    else:
        with get_db() as db:
            db.execute("UPDATE users SET role = ? WHERE id = ?", (role, uid))
        flash("Хэрэглэгчийн эрх шинэчлэгдлээ.", "success")
    return redirect(url_for("admin_users"))


@app.route("/admin/users/<int:uid>/delete", methods=["POST"])
@admin_required
def admin_user_delete(uid):
    if uid == g.user["id"]:
        flash("Өөрийгөө устгах боломжгүй.", "error")
    else:
        with get_db() as db:
            db.execute("DELETE FROM users WHERE id = ?", (uid,))
        flash("Хэрэглэгч устгагдлаа.", "success")
    return redirect(url_for("admin_users"))


def topic_form():
    f = request.form
    data = {k: f.get(k, "").strip() for k in ("title", "category", "icon", "summary", "body")}
    data["icon"] = data["icon"] or "📘"
    data["category"] = data["category"] or "Ерөнхий"
    if not data["title"] or not data["body"]:
        return data, "Гарчиг болон агуулга заавал байх ёстой."
    for key, limit, label in (("title", 160, "Гарчиг"), ("category", 60, "Ангилал"),
                              ("icon", 16, "Дүрс"), ("summary", 255, "Товч тайлбар")):
        if len(data[key]) > limit:
            return data, f"{label} {limit} тэмдэгтээс хэтрэхгүй байх ёстой."
    return data, None


@app.route("/admin/topics")
@admin_required
def admin_topics():
    return render_template("admin/topics.html", topics=get_db().execute("SELECT * FROM topics ORDER BY id").fetchall())


@app.route("/admin/topics/new", methods=["GET", "POST"])
@admin_required
def admin_topic_new():
    data = {"title": "", "category": "", "icon": "", "summary": "", "body": ""}
    if request.method == "POST":
        data, err = topic_form()
        if err:
            flash(err, "error")
        else:
            with get_db() as db:
                db.execute(
                    "INSERT INTO topics (title, category, icon, summary, body, created_at) VALUES (?,?,?,?,?,?)",
                    (data["title"], data["category"], data["icon"], data["summary"], data["body"], now()),
                )
            flash("Сэдэв нэмэгдлээ.", "success")
            return redirect(url_for("admin_topics"))
    return render_template("admin/topic_form.html", topic=data, is_new=True)


@app.route("/admin/topics/<int:tid>/edit", methods=["GET", "POST"])
@admin_required
def admin_topic_edit(tid):
    db = get_db()
    topic = db.execute("SELECT * FROM topics WHERE id = ?", (tid,)).fetchone()
    if topic is None:
        abort(404)
    if request.method == "POST":
        data, err = topic_form()
        if err:
            flash(err, "error")
            return render_template("admin/topic_form.html", topic=dict(data, id=tid), is_new=False)
        with db:
            db.execute(
                "UPDATE topics SET title=?, category=?, icon=?, summary=?, body=? WHERE id=?",
                (data["title"], data["category"], data["icon"], data["summary"], data["body"], tid),
            )
        flash("Сэдэв хадгалагдлаа.", "success")
        return redirect(url_for("admin_topics"))
    return render_template("admin/topic_form.html", topic=topic, is_new=False)


@app.route("/admin/topics/<int:tid>/icon", methods=["POST"])
@admin_required
def admin_topic_icon(tid):
    """Сэдвийн хуудсан дээрх дүрс (emoji)-ийг шууд солих (зөвхөн админ)."""
    icon = (request.form.get("icon") or "").strip()[:16] or "📘"
    db = get_db()
    if db.execute("SELECT 1 FROM topics WHERE id = ?", (tid,)).fetchone() is None:
        abort(404)
    with db:
        db.execute("UPDATE topics SET icon = ? WHERE id = ?", (icon, tid))
    return {"ok": True, "icon": icon}


@app.route("/admin/topics/<int:tid>/delete", methods=["POST"])
@admin_required
def admin_topic_delete(tid):
    with get_db() as db:
        db.execute("DELETE FROM topics WHERE id = ?", (tid,))
    flash("Сэдэв устгагдлаа.", "success")
    return redirect(url_for("admin_topics"))


def question_form():
    f = request.form
    text = f.get("text", "").strip()
    options = [f.get(f"opt{i}", "").strip() for i in range(4)]
    explanation = f.get("explanation", "").strip()
    try:
        correct = int(f.get("correct", "0"))
    except ValueError:
        correct = -1
    data = {"text": text, "options": options, "correct": correct, "explanation": explanation}
    if not text or not all(options):
        return data, "Асуулт болон 4 хариулт бүгд бөглөгдсөн байх ёстой."
    if len(text) > 500:
        return data, "Асуулт 500 тэмдэгтээс хэтрэхгүй байх ёстой."
    if not 0 <= correct < 4:
        return data, "Зөв хариултыг сонгоно уу."
    return data, None


def save_question(db, data, qid=None):
    opts = json.dumps(data["options"], ensure_ascii=False)
    if qid is None:
        db.execute("INSERT INTO questions (text, options, correct, explanation) VALUES (?,?,?,?)",
                   (data["text"], opts, data["correct"], data["explanation"]))
    else:
        db.execute("UPDATE questions SET text=?, options=?, correct=?, explanation=? WHERE id=?",
                   (data["text"], opts, data["correct"], data["explanation"], qid))


@app.route("/admin/questions")
@admin_required
def admin_questions():
    return render_template("admin/questions.html", questions=all_questions())


@app.route("/admin/questions/new", methods=["GET", "POST"])
@admin_required
def admin_question_new():
    q = {"text": "", "options": ["", "", "", ""], "correct": 0, "explanation": ""}
    if request.method == "POST":
        q, err = question_form()
        if err:
            flash(err, "error")
        else:
            with get_db() as db:
                save_question(db, q)
            flash("Асуулт нэмэгдлээ.", "success")
            return redirect(url_for("admin_questions"))
    return render_template("admin/question_form.html", q=q, is_new=True)


@app.route("/admin/questions/<int:qid>/edit", methods=["GET", "POST"])
@admin_required
def admin_question_edit(qid):
    db = get_db()
    row = db.execute("SELECT * FROM questions WHERE id = ?", (qid,)).fetchone()
    if row is None:
        abort(404)
    if request.method == "POST":
        q, err = question_form()
        if err:
            flash(err, "error")
            return render_template("admin/question_form.html", q=q, is_new=False, qid=qid)
        with db:
            save_question(db, q, qid)
        flash("Асуулт хадгалагдлаа.", "success")
        return redirect(url_for("admin_questions"))
    q = dict(row, options=json.loads(row["options"]))
    return render_template("admin/question_form.html", q=q, is_new=False, qid=qid)


@app.route("/admin/questions/<int:qid>/delete", methods=["POST"])
@admin_required
def admin_question_delete(qid):
    with get_db() as db:
        db.execute("DELETE FROM questions WHERE id = ?", (qid,))
    flash("Асуулт устгагдлаа.", "success")
    return redirect(url_for("admin_questions"))


@app.route("/admin/results")
@admin_required
def admin_results():
    rows = get_db().execute("""
        SELECT r.*, u.name, u.email FROM results r JOIN users u ON u.id = r.user_id
        ORDER BY r.id DESC LIMIT 200
    """).fetchall()
    return render_template("admin/results.html", results=rows)


# ====================== Алдааны хуудсууд ======================
@app.errorhandler(400)
def bad_request(_e):
    return render_template("error.html", code=400, title="Хүсэлт хүчингүй боллоо",
                           text="Хуудас хугацаа хэтэрсэн байж магадгүй. Хуудсаа дахин ачаалаад оролдоно уу."), 400


@app.errorhandler(403)
def forbidden(_e):
    return render_template("error.html", code=403, title="Хандах эрхгүй",
                           text="Энэ хуудсыг зөвхөн админ үзэх боломжтой."), 403


@app.errorhandler(404)
def not_found(_e):
    return render_template("error.html", code=404, title="Хуудас олдсонгүй",
                           text="Хайсан хуудас байхгүй эсвэл зөөгдсөн байна."), 404


if __name__ == "__main__":
    app.run(debug=os.environ.get("FLASK_DEBUG") == "1")
