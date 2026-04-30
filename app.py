import json
import os
import re
import sqlite3
import uuid
import tempfile
from datetime import datetime
from functools import wraps
from pathlib import Path

from flask import Flask, abort, flash, jsonify, redirect, render_template, request, send_from_directory, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename

try:
    import fitz  # PyMuPDF
except ImportError:  # pragma: no cover
    fitz = None

BASE_DIR = Path(__file__).resolve().parent
INSTANCE_DIR = BASE_DIR / "instance"
UPLOAD_DIR = BASE_DIR / "uploads"
CONVERTED_DIR = BASE_DIR / "converted"
DB_PATH = INSTANCE_DIR / "english_life.db"
ALLOWED_PDF_EXTENSIONS = {"pdf"}
ALLOWED_AUDIO_EXTENSIONS = {"mp3", "wav", "m4a", "ogg", "aac", "webm"}

for folder in (INSTANCE_DIR, UPLOAD_DIR, CONVERTED_DIR):
    folder.mkdir(exist_ok=True)

app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "english-life-dev-secret-change-me")
app.config["MAX_CONTENT_LENGTH"] = 120 * 1024 * 1024


QUESTION_TYPE_ALIASES = {
    "text": "text",
    "input": "text",
    "gap": "text",
    "completion": "text",
    "short": "text",
    "short_answer": "text",
    "sentence": "text",
    "summary": "text",
    "note": "text",
    "table": "text",
    "form": "text",
    "flowchart": "text",
    "tfn": "tfn",
    "truefalse": "tfn",
    "true_false_not_given": "tfn",
    "true/false/notgiven": "tfn",
    "true_false": "tfn",
    "ynng": "ynng",
    "yesno": "ynng",
    "yes_no_not_given": "ynng",
    "yes/no/notgiven": "ynng",
    "abcd": "abcd",
    "mcq": "abcd",
    "multiple": "abcd",
    "multiple_choice": "abcd",
    "choice": "abcd",
    "matching": "select",
    "match": "select",
    "select": "select",
    "dropdown": "select",
    "letters": "select",
    "multi": "multi",
    "multiple_select": "multi",
    "checkbox": "multi",
}

DEFAULT_SCHEMA_HELP = """Question type schema examples:
1-5=tfn
6-10=abcd
11-14=ynng
15-20=text
21-26=matching:A,B,C,D,E,F,G
27-30=select:North,South,East,West
31-32=multi:A,B,C,D,E

Aliases: tfn=True/False/Not Given, ynng=Yes/No/Not Given, abcd=A-D, text=typed answer.
"""


def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def table_columns(conn, table):
    return {row["name"] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}


def ensure_column(conn, table, column, definition):
    if column not in table_columns(conn, table):
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def init_db():
    conn = db()
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            full_name TEXT NOT NULL,
            email TEXT NOT NULL UNIQUE,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'student',
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS tests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            slug TEXT NOT NULL UNIQUE,
            test_type TEXT NOT NULL DEFAULT 'reading',
            pdf_filename TEXT NOT NULL,
            audio_filename TEXT,
            page_count INTEGER NOT NULL,
            duration_minutes INTEGER NOT NULL,
            question_count INTEGER NOT NULL,
            question_schema_json TEXT NOT NULL DEFAULT '{}',
            answer_key_json TEXT NOT NULL DEFAULT '{}',
            created_by INTEGER,
            created_at TEXT NOT NULL,
            FOREIGN KEY(created_by) REFERENCES users(id)
        );
        CREATE TABLE IF NOT EXISTS test_attempts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            test_id INTEGER NOT NULL,
            answers_json TEXT NOT NULL,
            score INTEGER,
            total INTEGER,
            started_at TEXT,
            submitted_at TEXT NOT NULL,
            FOREIGN KEY(user_id) REFERENCES users(id),
            FOREIGN KEY(test_id) REFERENCES tests(id)
        );
        CREATE TABLE IF NOT EXISTS writing_topics (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            task_type TEXT NOT NULL DEFAULT 'Task 2',
            prompt TEXT NOT NULL,
            min_words INTEGER NOT NULL DEFAULT 250,
            is_active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS writing_submissions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            topic_id INTEGER NOT NULL,
            essay TEXT NOT NULL,
            word_count INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'pending',
            feedback TEXT,
            score TEXT,
            submitted_at TEXT NOT NULL,
            reviewed_at TEXT,
            FOREIGN KEY(user_id) REFERENCES users(id),
            FOREIGN KEY(topic_id) REFERENCES writing_topics(id)
        );
        """
    )
    ensure_column(conn, "tests", "test_type", "TEXT NOT NULL DEFAULT 'reading'")
    ensure_column(conn, "tests", "audio_filename", "TEXT")
    ensure_column(conn, "tests", "question_schema_json", "TEXT NOT NULL DEFAULT '{}'")

    admin = conn.execute("SELECT id FROM users WHERE role='admin' LIMIT 1").fetchone()
    if not admin:
        conn.execute(
            "INSERT INTO users(full_name,email,password_hash,role,created_at) VALUES(?,?,?,?,?)",
            ("English Life Admin", "admin@englishlife.local", generate_password_hash("Admin12345"), "admin", now()),
        )
    topics = conn.execute("SELECT COUNT(*) AS c FROM writing_topics").fetchone()["c"]
    if topics == 0:
        conn.executemany(
            "INSERT INTO writing_topics(title,task_type,prompt,min_words,is_active,created_at) VALUES(?,?,?,?,?,?)",
            [
                ("Technology and education", "Task 2", "Some people believe technology makes education more effective, while others think it distracts students. Discuss both views and give your own opinion.", 250, 1, now()),
                ("City life and health", "Task 2", "Living in large cities can affect people's health. What are the main causes and what solutions can you suggest?", 250, 1, now()),
                ("International travel", "Task 2", "International travel is becoming cheaper and more common. Do the advantages outweigh the disadvantages?", 250, 1, now()),
                ("Academic chart summary", "Task 1", "The chart below shows changes in study habits among students. Summarise the information by selecting and reporting the main features.", 150, 1, now()),
            ],
        )
    tests = conn.execute("SELECT COUNT(*) AS c FROM tests").fetchone()["c"]
    demo_png = CONVERTED_DIR / "demo-reading-mock" / "page_001.png"
    demo_pdf = UPLOAD_DIR / "demo_ielts_mock.pdf"
    if tests == 0 and demo_png.exists() and demo_pdf.exists():
        demo_key = {str(i): "A" for i in range(1, 41)}
        demo_schema = build_default_schema(40, "abcd")
        conn.execute(
            """INSERT INTO tests(title,slug,test_type,pdf_filename,audio_filename,page_count,duration_minutes,question_count,question_schema_json,answer_key_json,created_by,created_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
            ("Demo IELTS Reading Mock", "demo-reading-mock", "reading", "demo_ielts_mock.pdf", None, 1, 60, 40, json.dumps(demo_schema), json.dumps(demo_key), 1, now()),
        )
    conn.commit()
    conn.close()


def extension(filename):
    return filename.rsplit(".", 1)[1].lower() if "." in filename else ""


def allowed_pdf(filename):
    return extension(filename) in ALLOWED_PDF_EXTENSIONS


def allowed_audio(filename):
    return extension(filename) in ALLOWED_AUDIO_EXTENSIONS


def slugify(value):
    value = value.lower().strip()
    value = re.sub(r"[^a-z0-9]+", "-", value).strip("-")
    return value or "ielts-mock"


def safe_int(value, default, minimum=1, maximum=240):
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return max(minimum, min(maximum, number))


def parse_answer_key(raw):
    answers = {}
    for line in (raw or "").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        match = re.match(r"^(\d{1,3})\s*(?:[\.:=\-\)]|\s)\s*(.+?)\s*$", line)
        if match:
            answers[str(int(match.group(1)))] = match.group(2).strip()
    return answers


def expand_question_numbers(token, question_count):
    numbers = set()
    for part in re.split(r"[,\s]+", token.strip()):
        if not part:
            continue
        m = re.match(r"^(\d{1,3})\s*-\s*(\d{1,3})$", part)
        if m:
            start, end = int(m.group(1)), int(m.group(2))
            if start > end:
                start, end = end, start
            numbers.update(range(start, end + 1))
        elif part.isdigit():
            numbers.add(int(part))
    return [n for n in sorted(numbers) if 1 <= n <= question_count]


def normalize_question_type(raw_type):
    raw = (raw_type or "text").strip().lower().replace(" ", "_").replace("-", "_")
    return QUESTION_TYPE_ALIASES.get(raw, raw if raw in {"text", "tfn", "ynng", "abcd", "select", "multi"} else "text")


def default_options(q_type):
    if q_type == "tfn":
        return ["TRUE", "FALSE", "NOT GIVEN"]
    if q_type == "ynng":
        return ["YES", "NO", "NOT GIVEN"]
    if q_type == "abcd":
        return ["A", "B", "C", "D"]
    return []


def build_default_schema(question_count, q_type="text"):
    q_type = normalize_question_type(q_type)
    return {str(i): {"type": q_type, "options": default_options(q_type)} for i in range(1, question_count + 1)}


def parse_question_schema(raw, question_count, fill_default=True):
    schema = {}
    default_type = "text"
    for line in (raw or "").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.lower().startswith("default"):
            _, value = re.split(r"[:=]", line, maxsplit=1) if re.search(r"[:=]", line) else ("default", "text")
            default_type = normalize_question_type(value.split(":", 1)[0])
            continue
        match = re.match(r"^([\d,\s\-]+)\s*(?:=|:)\s*([A-Za-z0-9_\-/ ]+)(?:\s*:\s*(.+))?$", line)
        if not match:
            continue
        q_numbers = expand_question_numbers(match.group(1), question_count)
        q_type = normalize_question_type(match.group(2))
        options = default_options(q_type)
        if match.group(3):
            options = [opt.strip() for opt in re.split(r"[,|]", match.group(3)) if opt.strip()]
        for q in q_numbers:
            schema[str(q)] = {"type": q_type, "options": options}
    if not fill_default:
        return schema
    default_schema = build_default_schema(question_count, default_type)
    default_schema.update(schema)
    return default_schema


def extract_pdf_text(pdf_path: Path):
    """Return text from a real text PDF. Scanned image PDFs may return little/no text."""
    if fitz is None:
        return ""
    try:
        doc = fitz.open(pdf_path)
        chunks = []
        for page in doc:
            chunks.append(page.get_text("text"))
        doc.close()
        return "\n".join(chunks)
    except Exception:
        return ""


def question_range_matches(text):
    # Most IELTS PDFs write section instructions as "Questions 1-5" or "Questions 27–30".
    pattern = re.compile(r"\bQuestions?\s+(\d{1,3})(?:\s*[-–—to]+\s*(\d{1,3}))?\b", re.IGNORECASE)
    matches = []
    for match in pattern.finditer(text):
        start = int(match.group(1))
        end = int(match.group(2) or match.group(1))
        if start > end:
            start, end = end, start
        matches.append({"start": start, "end": end, "pos": match.start(), "label": match.group(0)})
    return matches


def letter_range_options(block):
    # Extract options from instructions like "A-D", "A, B, C or D", "A-G".
    upper = block.upper()
    range_match = re.search(r"\b([A-H])\s*[-–—]\s*([A-H])\b", upper)
    if range_match:
        first, last = range_match.group(1), range_match.group(2)
        a, b = ord(first), ord(last)
        if a <= b:
            return [chr(code) for code in range(a, b + 1)]
    list_match = re.search(r"\b([A-H])\s*,\s*([A-H])(?:\s*,\s*([A-H]))?(?:\s*,?\s*(?:OR|AND)\s*([A-H]))", upper)
    if list_match:
        return [x for x in list_match.groups() if x]
    return []


def classify_question_block(block, test_type="reading"):
    text = re.sub(r"\s+", " ", block or " ").strip()
    lower = text.lower()
    upper = text.upper()
    options = []
    confidence = 0.55
    reason = "fallback typed answer"

    if all(token in upper for token in ["TRUE", "FALSE", "NOT GIVEN"]):
        return {"type": "tfn", "options": default_options("tfn"), "confidence": 0.98, "reason": "TRUE/FALSE/NOT GIVEN instruction detected"}

    if all(token in upper for token in ["YES", "NO", "NOT GIVEN"]):
        return {"type": "ynng", "options": default_options("ynng"), "confidence": 0.98, "reason": "YES/NO/NOT GIVEN instruction detected"}

    choose_multi = re.search(r"\bchoose\s+(two|three|four|2|3|4)\b", lower) or "two letters" in lower or "three letters" in lower
    if choose_multi:
        options = letter_range_options(text) or ["A", "B", "C", "D", "E"]
        return {"type": "multi", "options": options, "confidence": 0.92, "reason": "multi-letter choice instruction detected"}

    matching_context = any(phrase in lower for phrase in [
        "match each", "match the", "matching", "which paragraph", "which section", "which person",
        "which writer", "correct paragraph", "list of headings", "choose the correct heading",
        "from the box", "from the list"
    ])

    single_choice = "choose the correct letter" in lower or "choose the correct answer" in lower or "multiple choice" in lower
    if single_choice and not matching_context:
        options = letter_range_options(text) or ["A", "B", "C", "D"]
        return {"type": "abcd", "options": options[:4] if len(options) >= 4 else default_options("abcd"), "confidence": 0.86, "reason": "single multiple-choice instruction detected"}

    if matching_context or "write the correct letter" in lower:
        options = letter_range_options(text) or ["A", "B", "C", "D", "E", "F", "G", "H"]
        return {"type": "select", "options": options, "confidence": 0.88, "reason": "matching / heading / paragraph-letter instruction detected"}

    completion_words = [
        "complete the notes", "complete the table", "complete the form", "complete the sentences",
        "complete the summary", "complete the flow-chart", "complete the flowchart", "complete the diagram",
        "write one word", "one word only", "no more than", "short-answer", "short answer",
        "answer the questions below", "write your answers", "sentence completion", "summary completion",
        "note completion", "form completion", "table completion", "flow-chart completion", "diagram label",
        "label the diagram", "label the map", "label the plan"
    ]
    if any(phrase in lower for phrase in completion_words):
        return {"type": "text", "options": [], "confidence": 0.9, "reason": "completion / typed-answer instruction detected"}

    return {"type": "text", "options": [], "confidence": confidence, "reason": reason}


def auto_detect_question_schema(pdf_path: Path, question_count, test_type="reading"):
    text = extract_pdf_text(pdf_path)
    report = {
        "mode": "auto",
        "has_text": bool(text and len(text.strip()) > 80),
        "detected_blocks": [],
        "warnings": [],
    }
    schema = build_default_schema(question_count, "text")
    if not report["has_text"]:
        report["warnings"].append("PDF text layer topilmadi. Ehtimol PDF skaner rasm. Barcha savollar typed answer sifatida qo'yildi.")
        return schema, report

    matches = [m for m in question_range_matches(text) if 1 <= m["start"] <= question_count and 1 <= m["end"] <= question_count]
    if not matches:
        report["warnings"].append("Questions 1-5 kabi range instruction topilmadi. Barcha savollar typed answer sifatida qo'yildi.")
        return schema, report

    matches = sorted(matches, key=lambda item: item["pos"])
    for idx, item in enumerate(matches):
        next_pos = matches[idx + 1]["pos"] if idx + 1 < len(matches) else min(len(text), item["pos"] + 2500)
        block = text[item["pos"]:next_pos]
        detected = classify_question_block(block, test_type)
        for q in range(item["start"], item["end"] + 1):
            schema[str(q)] = {"type": detected["type"], "options": detected["options"]}
        report["detected_blocks"].append({
            "range": f"{item['start']}-{item['end']}",
            "type": detected["type"],
            "options": detected["options"],
            "confidence": detected["confidence"],
            "reason": detected["reason"],
        })

    covered = set()
    for item in matches:
        covered.update(range(item["start"], item["end"] + 1))
    missing = [q for q in range(1, question_count + 1) if q not in covered]
    if missing:
        report["warnings"].append(f"{len(missing)} ta savol uchun range topilmadi; ular typed answer sifatida qoldi.")
    return schema, report


def schema_to_lines(schema, question_count):
    lines = []
    start = 1
    def key_for(q):
        rule = schema.get(str(q), {"type": "text", "options": []})
        return (rule.get("type", "text"), tuple(rule.get("options") or []))
    while start <= question_count:
        current = key_for(start)
        end = start
        while end + 1 <= question_count and key_for(end + 1) == current:
            end += 1
        qtype, options = current
        left = str(start) if start == end else f"{start}-{end}"
        line = f"{left}={qtype}"
        if options and qtype in {"select", "multi"}:
            line += ":" + ",".join(options)
        lines.append(line)
        start = end + 1
    return "\n".join(lines)


def normalize_answer(value):
    if isinstance(value, list):
        return ",".join(sorted(normalize_answer(v) for v in value if normalize_answer(v)))
    value = str(value or "").strip().lower()
    value = re.sub(r"\s+", " ", value)
    return value


def answer_is_correct(user_answer, correct_answer):
    user = normalize_answer(user_answer)
    acceptable = [normalize_answer(item) for item in re.split(r"\s*\|\s*", str(correct_answer or ""))]
    return bool(user) and user in acceptable


def convert_pdf(pdf_path: Path, slug: str, zoom: float = 2.0):
    if fitz is None:
        raise RuntimeError("PyMuPDF o'rnatilmagan. requirements.txt ni install qiling.")
    out = CONVERTED_DIR / slug
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("page_*.png"):
        old.unlink()
    doc = fitz.open(pdf_path)
    pages = []
    matrix = fitz.Matrix(zoom, zoom)
    for idx, page in enumerate(doc, start=1):
        pix = page.get_pixmap(matrix=matrix, alpha=False)
        name = f"page_{idx:03d}.png"
        pix.save(out / name)
        pages.append({"number": idx, "image": name, "width": pix.width, "height": pix.height})
    doc.close()
    return pages


def current_user():
    uid = session.get("user_id")
    if not uid:
        return None
    conn = db()
    user = conn.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    conn.close()
    return user


@app.context_processor
def inject_user():
    return {"current_user": current_user()}


def login_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not session.get("user_id"):
            flash("Avval login qiling.", "warning")
            return redirect(url_for("login", next=request.path))
        return fn(*args, **kwargs)
    return wrapper


def admin_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        user = current_user()
        if not user or user["role"] != "admin":
            abort(403)
        return fn(*args, **kwargs)
    return wrapper


@app.route("/")
def home():
    conn = db()
    tests_count = conn.execute("SELECT COUNT(*) AS c FROM tests").fetchone()["c"]
    reading_count = conn.execute("SELECT COUNT(*) AS c FROM tests WHERE test_type='reading'").fetchone()["c"]
    listening_count = conn.execute("SELECT COUNT(*) AS c FROM tests WHERE test_type='listening'").fetchone()["c"]
    topics_count = conn.execute("SELECT COUNT(*) AS c FROM writing_topics WHERE is_active=1").fetchone()["c"]
    conn.close()
    return render_template("home.html", tests_count=tests_count, reading_count=reading_count, listening_count=listening_count, topics_count=topics_count)


@app.route("/signup", methods=["GET", "POST"])
def signup():
    if request.method == "POST":
        full_name = request.form.get("full_name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        if len(full_name) < 2 or "@" not in email or len(password) < 6:
            flash("Ism, email va kamida 6 belgili parol kiriting.", "danger")
            return redirect(url_for("signup"))
        try:
            conn = db()
            cur = conn.execute(
                "INSERT INTO users(full_name,email,password_hash,role,created_at) VALUES(?,?,?,?,?)",
                (full_name, email, generate_password_hash(password), "student", now()),
            )
            conn.commit()
            session["user_id"] = cur.lastrowid
            flash("Account yaratildi. Xush kelibsiz!", "success")
            return redirect(url_for("dashboard"))
        except sqlite3.IntegrityError:
            flash("Bu email bilan account bor.", "danger")
        finally:
            conn.close()
    return render_template("auth.html", mode="signup")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        conn = db()
        user = conn.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
        conn.close()
        if user and check_password_hash(user["password_hash"], password):
            session["user_id"] = user["id"]
            flash("Login muvaffaqiyatli.", "success")
            next_url = request.args.get("next")
            if user["role"] == "admin":
                return redirect(next_url or url_for("admin"))
            return redirect(next_url or url_for("dashboard"))
        flash("Email yoki parol xato.", "danger")
    return render_template("auth.html", mode="login")


@app.route("/logout")
def logout():
    session.clear()
    flash("Accountdan chiqildi.", "info")
    return redirect(url_for("home"))


@app.route("/dashboard")
@login_required
def dashboard():
    conn = db()
    tests = conn.execute("SELECT * FROM tests ORDER BY id DESC").fetchall()
    topics = conn.execute("SELECT * FROM writing_topics WHERE is_active=1 ORDER BY id DESC").fetchall()
    submissions = conn.execute(
        """SELECT ws.*, wt.title AS topic_title FROM writing_submissions ws
           JOIN writing_topics wt ON wt.id=ws.topic_id WHERE ws.user_id=? ORDER BY ws.id DESC""",
        (session["user_id"],),
    ).fetchall()
    conn.close()
    reading_tests = [test for test in tests if test["test_type"] == "reading"]
    listening_tests = [test for test in tests if test["test_type"] == "listening"]
    other_tests = [test for test in tests if test["test_type"] not in {"reading", "listening"}]
    return render_template("dashboard.html", tests=tests, reading_tests=reading_tests, listening_tests=listening_tests, other_tests=other_tests, topics=topics, submissions=submissions)


@app.route("/converted/<slug>/<path:filename>")
def converted_file(slug, filename):
    return send_from_directory(CONVERTED_DIR / slug, filename)


@app.route("/uploads/<path:filename>")
def uploaded_file(filename):
    return send_from_directory(UPLOAD_DIR, filename)


@app.route("/test/<int:test_id>")
@login_required
def test_player(test_id):
    conn = db()
    test = conn.execute("SELECT * FROM tests WHERE id=?", (test_id,)).fetchone()
    conn.close()
    if not test:
        abort(404)
    pages = []
    for p in sorted((CONVERTED_DIR / test["slug"]).glob("page_*.png")):
        pages.append({"number": len(pages) + 1, "url": url_for("converted_file", slug=test["slug"], filename=p.name)})
    answer_key = json.loads(test["answer_key_json"] or "{}")
    question_schema = json.loads(test["question_schema_json"] or "{}")
    if not question_schema:
        question_schema = build_default_schema(test["question_count"], "text")
    audio_url = url_for("uploaded_file", filename=test["audio_filename"]) if test["audio_filename"] else None
    return render_template("test_player.html", test=test, pages=pages, answer_key=answer_key, question_schema=question_schema, audio_url=audio_url)


@app.post("/api/test/<int:test_id>/submit")
@login_required
def submit_test(test_id):
    payload = request.get_json(force=True)
    answers = payload.get("answers", {})
    started_at = payload.get("started_at")
    conn = db()
    test = conn.execute("SELECT * FROM tests WHERE id=?", (test_id,)).fetchone()
    if not test:
        conn.close()
        abort(404)
    key = json.loads(test["answer_key_json"] or "{}")
    score = None
    total = None
    if key:
        total = len(key)
        score = 0
        for q, correct in key.items():
            if answer_is_correct(answers.get(q, ""), correct):
                score += 1
    conn.execute(
        "INSERT INTO test_attempts(user_id,test_id,answers_json,score,total,started_at,submitted_at) VALUES(?,?,?,?,?,?,?)",
        (session["user_id"], test_id, json.dumps(answers, ensure_ascii=False), score, total, started_at, now()),
    )
    conn.commit()
    conn.close()
    return jsonify({"ok": True, "score": score, "total": total})


@app.route("/writing/<int:topic_id>", methods=["GET", "POST"])
@login_required
def writing_editor(topic_id):
    conn = db()
    topic = conn.execute("SELECT * FROM writing_topics WHERE id=? AND is_active=1", (topic_id,)).fetchone()
    if not topic:
        conn.close()
        abort(404)
    if request.method == "POST":
        essay = request.form.get("essay", "").strip()
        words = len(re.findall(r"\b[\w'-]+\b", essay))
        if words < 20:
            flash("Essay juda qisqa. Kamida 20 ta so'z yozing.", "warning")
            conn.close()
            return redirect(url_for("writing_editor", topic_id=topic_id))
        conn.execute(
            "INSERT INTO writing_submissions(user_id,topic_id,essay,word_count,status,submitted_at) VALUES(?,?,?,?,?,?)",
            (session["user_id"], topic_id, essay, words, "pending", now()),
        )
        conn.commit()
        conn.close()
        flash("Essay admin tekshirishi uchun yuborildi.", "success")
        return redirect(url_for("dashboard"))
    conn.close()
    return render_template("writing_editor.html", topic=topic)


@app.route("/admin", methods=["GET", "POST"])
@login_required
@admin_required
def admin():
    if request.method == "POST":
        title = request.form.get("title", "").strip()
        test_type = request.form.get("test_type", "reading").strip().lower()
        if test_type not in {"reading", "listening"}:
            test_type = "reading"
        duration = safe_int(request.form.get("duration_minutes"), 60, 1, 240)
        question_count = safe_int(request.form.get("question_count"), 40, 1, 120)
        file = request.files.get("pdf")
        audio = request.files.get("audio")
        if not title or not file or not allowed_pdf(file.filename):
            flash("PDF va test title majburiy.", "danger")
            return redirect(url_for("admin") + "#tests")
        base_slug = slugify(title)
        slug = f"{base_slug}-{uuid.uuid4().hex[:6]}"
        safe_name = secure_filename(file.filename)
        pdf_filename = f"{slug}-{safe_name}"
        pdf_path = UPLOAD_DIR / pdf_filename
        file.save(pdf_path)
        audio_filename = None
        if audio and audio.filename:
            if not allowed_audio(audio.filename):
                flash("Audio fayl formati noto'g'ri. MP3/WAV/M4A/OGG/AAC/WebM yuklang.", "danger")
                return redirect(url_for("admin") + "#tests")
            audio_safe = secure_filename(audio.filename)
            audio_filename = f"{slug}-{audio_safe}"
            audio.save(UPLOAD_DIR / audio_filename)
        try:
            pages = convert_pdf(pdf_path, slug)
        except Exception as exc:
            flash(f"PDF convert xatosi: {exc}", "danger")
            return redirect(url_for("admin") + "#tests")
        answer_key = parse_answer_key(request.form.get("answer_key"))
        manual_schema_raw = request.form.get("question_schema", "")
        auto_schema_enabled = request.form.get("auto_schema") == "on"
        if auto_schema_enabled:
            question_schema, detection_report = auto_detect_question_schema(pdf_path, question_count, test_type)
            manual_overrides = parse_question_schema(manual_schema_raw, question_count, fill_default=False)
            question_schema.update(manual_overrides)
            detected_count = len(detection_report.get("detected_blocks", []))
            if detection_report.get("warnings"):
                flash("Auto-detect ogohlantirish: " + " ".join(detection_report["warnings"]), "warning")
            flash(f"Savol turlari avtomatik aniqlandi: {detected_count} ta instruction block. Manual yozilgan qatorlar override qilindi.", "info")
        else:
            question_schema = parse_question_schema(manual_schema_raw, question_count)
        conn = db()
        conn.execute(
            """INSERT INTO tests(title,slug,test_type,pdf_filename,audio_filename,page_count,duration_minutes,question_count,question_schema_json,answer_key_json,created_by,created_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
            (title, slug, test_type, pdf_filename, audio_filename, len(pages), duration, question_count, json.dumps(question_schema, ensure_ascii=False), json.dumps(answer_key, ensure_ascii=False), session["user_id"], now()),
        )
        conn.commit()
        conn.close()
        flash("IELTS mock CD test playerga aylantirildi.", "success")
        return redirect(url_for("admin") + "#tests")

    conn = db()
    tests = conn.execute("SELECT * FROM tests ORDER BY id DESC").fetchall()
    users = conn.execute("SELECT id,full_name,email,role,created_at FROM users ORDER BY id DESC").fetchall()
    topics = conn.execute("SELECT * FROM writing_topics ORDER BY id DESC").fetchall()
    submissions = conn.execute(
        """SELECT ws.*, u.full_name, u.email, wt.title AS topic_title FROM writing_submissions ws
           JOIN users u ON u.id=ws.user_id JOIN writing_topics wt ON wt.id=ws.topic_id ORDER BY ws.id DESC"""
    ).fetchall()
    attempts = conn.execute(
        """SELECT ta.*, u.full_name, t.title, t.test_type FROM test_attempts ta
           JOIN users u ON u.id=ta.user_id JOIN tests t ON t.id=ta.test_id ORDER BY ta.id DESC LIMIT 25"""
    ).fetchall()
    admin_user = conn.execute("SELECT * FROM users WHERE id=?", (session["user_id"],)).fetchone()
    conn.close()
    return render_template("admin.html", tests=tests, users=users, topics=topics, submissions=submissions, attempts=attempts, admin_user=admin_user, schema_help=DEFAULT_SCHEMA_HELP)




@app.post("/api/admin/detect-schema")
@login_required
@admin_required
def api_detect_schema():
    file = request.files.get("pdf")
    question_count = safe_int(request.form.get("question_count"), 40, 1, 120)
    test_type = request.form.get("test_type", "reading").strip().lower()
    if test_type not in {"reading", "listening"}:
        test_type = "reading"
    if not file or not allowed_pdf(file.filename):
        return jsonify({"ok": False, "error": "PDF fayl yuboring."}), 400
    suffix = "." + extension(file.filename)
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
            tmp_path = Path(tmp.name)
            file.save(tmp_path)
        schema, report = auto_detect_question_schema(tmp_path, question_count, test_type)
        return jsonify({
            "ok": True,
            "schema": schema,
            "schema_text": schema_to_lines(schema, question_count),
            "report": report,
        })
    finally:
        if tmp_path and tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


@app.post("/admin/topic/create")
@login_required
@admin_required
def admin_create_topic():
    title = request.form.get("title", "").strip()
    task_type = request.form.get("task_type", "Task 2").strip()
    prompt = request.form.get("prompt", "").strip()
    min_words = safe_int(request.form.get("min_words"), 250, 50, 500)
    if not title or not prompt:
        flash("Writing topic title va prompt majburiy.", "danger")
        return redirect(url_for("admin") + "#writing")
    conn = db()
    conn.execute(
        "INSERT INTO writing_topics(title,task_type,prompt,min_words,is_active,created_at) VALUES(?,?,?,?,?,?)",
        (title, task_type, prompt, min_words, 1, now()),
    )
    conn.commit()
    conn.close()
    flash("Writing topic qo'shildi.", "success")
    return redirect(url_for("admin") + "#writing")


@app.post("/admin/topic/<int:topic_id>/toggle")
@login_required
@admin_required
def admin_toggle_topic(topic_id):
    conn = db()
    topic = conn.execute("SELECT is_active FROM writing_topics WHERE id=?", (topic_id,)).fetchone()
    if topic:
        conn.execute("UPDATE writing_topics SET is_active=? WHERE id=?", (0 if topic["is_active"] else 1, topic_id))
        conn.commit()
    conn.close()
    return redirect(url_for("admin") + "#writing")


@app.post("/admin/submission/<int:submission_id>/feedback")
@login_required
@admin_required
def admin_feedback(submission_id):
    feedback = request.form.get("feedback", "").strip()
    score = request.form.get("score", "").strip()
    conn = db()
    conn.execute(
        "UPDATE writing_submissions SET feedback=?, score=?, status='reviewed', reviewed_at=? WHERE id=?",
        (feedback, score, now(), submission_id),
    )
    conn.commit()
    conn.close()
    flash("Feedback userga yuborildi.", "success")
    return redirect(url_for("admin") + "#submissions")


@app.post("/admin/account")
@login_required
@admin_required
def admin_account():
    full_name = request.form.get("full_name", "").strip()
    email = request.form.get("email", "").strip().lower()
    password = request.form.get("password", "")
    if not full_name or "@" not in email:
        flash("Admin ism va emailni to'g'ri kiriting.", "danger")
        return redirect(url_for("admin") + "#settings")
    conn = db()
    try:
        if password:
            if len(password) < 6:
                flash("Yangi parol kamida 6 belgi bo'lishi kerak.", "danger")
                return redirect(url_for("admin") + "#settings")
            conn.execute("UPDATE users SET full_name=?, email=?, password_hash=? WHERE id=?", (full_name, email, generate_password_hash(password), session["user_id"]))
        else:
            conn.execute("UPDATE users SET full_name=?, email=? WHERE id=?", (full_name, email, session["user_id"]))
        conn.commit()
        flash("Admin account yangilandi.", "success")
    except sqlite3.IntegrityError:
        flash("Bu email allaqachon ishlatilgan.", "danger")
    finally:
        conn.close()
    return redirect(url_for("admin") + "#settings")


@app.errorhandler(403)
def forbidden(_):
    return render_template("error.html", code=403, message="Bu sahifaga kirish huquqingiz yo'q."), 403


@app.errorhandler(404)
def not_found(_):
    return render_template("error.html", code=404, message="Sahifa topilmadi."), 404


init_db()

if __name__ == "__main__":
    app.run(debug=True, host="127.0.0.1", port=5000)
