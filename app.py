"""
Gmail AI Security System — Enhanced v2
Features:
 - AI Reply (Formal / Friendly / Short / Professional)
 - Auto-Reply toggle (ON/OFF)
 - Reply Suggestions (3 quick replies)
 - Email Summary
 - Sentiment Analysis (Angry / Positive / Neutral)
 - Priority Detection (Urgent highlight)
 - Attachment Detection
 - Spam Explanation in UI
 - BERT + Keyword spam detection (Ollama REMOVED — lighter & faster)
 - Anthropic Claude API for AI features
"""

import imaplib
import email
from email.header import decode_header
from email.utils import parsedate_to_datetime
import json
import os
import sqlite3
import smtplib
import threading
import time
import re
import requests
from datetime import datetime
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from flask import Flask, jsonify, request, render_template, session
from flask_cors import CORS

app = Flask(__name__)
app.secret_key = "gmail_ai_secret_key_2024"
CORS(app)

DB_PATH = "emails.db"
# Set your key here OR pass via env: GROQ_API_KEY=gsk_...
# Get a FREE key at: https://console.groq.com (no credit card needed)
# Free tier: 14,400 req/day, 30 req/min — much faster than Gemini!
GROQ_API_KEY = os.environ.get("GROQ_API_KEY", "")
GROQ_MODEL   = "llama-3.1-8b-instant"   # Fast, free, high limits

# ─── DATABASE ────────────────────────────────────────────────────────────────

def init_db():
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    c = conn.cursor()
    c.execute("""
        CREATE TABLE IF NOT EXISTS emails (
            id              TEXT PRIMARY KEY,
            sender          TEXT,
            sender_email    TEXT,
            subject         TEXT,
            body            TEXT,
            preview         TEXT,
            date            TEXT,
            timestamp       INTEGER,
            unread          INTEGER DEFAULT 1,
            starred         INTEGER DEFAULT 0,
            folder          TEXT DEFAULT 'inbox',
            ai_spam         TEXT DEFAULT 'Not Spam',
            spam_score      REAL DEFAULT 0.0,
            spam_reason     TEXT DEFAULT '',
            priority        INTEGER DEFAULT 0,
            sentiment       TEXT DEFAULT 'neutral',
            summary         TEXT DEFAULT '',
            has_attachments INTEGER DEFAULT 0
        )
    """)
    # Migrate existing DB — add new columns if absent
    for col, ctype, default in [
        ("priority",        "INTEGER", "0"),
        ("sentiment",       "TEXT",    "'neutral'"),
        ("summary",         "TEXT",    "''"),
        ("has_attachments", "INTEGER", "0"),
    ]:
        try:
            c.execute(f"ALTER TABLE emails ADD COLUMN {col} {ctype} DEFAULT {default}")
        except Exception:
            pass

    c.execute("""
        CREATE TABLE IF NOT EXISTS blocked_senders (
            email      TEXT PRIMARY KEY,
            name       TEXT,
            blocked_at TEXT
        )
    """)
    c.execute("""
        CREATE TABLE IF NOT EXISTS settings (
            key   TEXT PRIMARY KEY,
            value TEXT
        )
    """)
    conn.commit()
    conn.close()

def get_db():
    conn = sqlite3.connect(DB_PATH, timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn

def setting_get(key, default=""):
    try:
        conn = get_db()
        row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        conn.close()
        return row["value"] if row else default
    except Exception:
        return default

def setting_set(key, value):
    conn = get_db()
    conn.execute("INSERT OR REPLACE INTO settings VALUES (?,?)", (key, value))
    conn.commit()
    conn.close()

# ─── GROQ API (FREE — 14,400 req/day, 30 req/min) ────────────────────────────
# 100% Free, no credit card needed.
# Get your free key at: https://console.groq.com → Sign up → API Keys → Create
# Free limits: 14,400 requests/day · 30 requests/minute · No billing required

def get_api_key():
    if GROQ_API_KEY:
        return GROQ_API_KEY
    return setting_get("groq_api_key", "")

def call_claude(messages, system="", max_tokens=1024, _retry=0):
    """Call Groq API (free — llama-3.1-8b-instant). Auto-retries on rate limit."""
    api_key = get_api_key()
    if not api_key:
        return None, "⚙️ Groq API key not set. Go to AI Settings in the sidebar."
    try:
        groq_messages = []
        if system:
            groq_messages.append({"role": "system", "content": system})
        groq_messages.extend(messages)

        resp = requests.post(
            "https://api.groq.com/openai/v1/chat/completions",
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            json={
                "model": GROQ_MODEL,
                "messages": groq_messages,
                "max_tokens": max_tokens,
                "temperature": 0.7,
            },
            timeout=30,
        )
        if resp.status_code == 200:
            return resp.json()["choices"][0]["message"]["content"], None
        elif resp.status_code == 401:
            return None, "❌ Invalid Groq API key. Please check AI Settings."
        elif resp.status_code == 429:
            # Auto-retry up to 3 times with increasing delay
            if _retry < 3:
                wait = (_retry + 1) * 4   # 4s, 8s, 12s
                time.sleep(wait)
                return call_claude(messages, system, max_tokens, _retry + 1)
            return None, "⏳ Too many requests — please wait 30 seconds and try again."
        else:
            return None, f"API error {resp.status_code}"
    except requests.exceptions.Timeout:
        return None, "⏱️ Request timed out — try again."
    except Exception as e:
        return None, str(e)

# ─── PRIORITY & SENTIMENT & ATTACHMENT DETECTION ─────────────────────────────

PRIORITY_KEYWORDS = [
    "urgent", "asap", "immediately", "deadline", "critical",
    "time-sensitive", "action required", "respond immediately",
    "due today", "overdue", "emergency", "last chance",
    "expires today", "final notice", "please reply urgently",
]

ANGRY_WORDS = [
    "angry", "frustrated", "upset", "complaint", "unacceptable",
    "terrible", "awful", "disgusted", "disappointed", "outraged",
    "ridiculous", "horrible", "never again", "waste", "pathetic",
    "useless", "worst", "scam", "fraud", "demand", "furious",
]

HAPPY_WORDS = [
    "thank", "appreciate", "great", "wonderful", "excellent",
    "fantastic", "amazing", "love", "perfect", "brilliant",
    "happy", "pleased", "satisfied", "good job", "well done",
    "impressed", "delighted", "grateful", "congratulations",
]

def detect_priority(subject, body):
    text = (subject + " " + body).lower()
    hits = [kw for kw in PRIORITY_KEYWORDS if kw in text]
    return (1, hits) if hits else (0, [])

def detect_sentiment(subject, body):
    text = (subject + " " + body).lower()
    angry  = sum(1 for w in ANGRY_WORDS if w in text)
    happy  = sum(1 for w in HAPPY_WORDS if w in text)
    if angry >= 2 and angry > happy:
        return "angry"
    if happy >= 1 and happy >= angry:
        return "positive"
    return "neutral"

def detect_attachment_issue(msg, body_text):
    """Returns: 0=none, 1=has attachments, 2=mentions but missing"""
    has_real = any(
        "attachment" in str(p.get("Content-Disposition", ""))
        for p in (msg.walk() if msg.is_multipart() else [msg])
    )
    if has_real:
        return 1
    phrases = ["see attached", "find attached", "please find", "attached is",
               "attachment:", "i have attached", "attached herewith", "enclosed herewith"]
    if any(p in body_text.lower() for p in phrases):
        return 2
    return 0

# ─── SPAM DETECTION (BERT + Keywords, Ollama removed) ─────────────────────────

SPAM_KEYWORDS = [
    "win", "winner", "prize", "lottery", "claim", "free money",
    "act now", "limited time", "click here", "verify account",
    "suspended", "bitcoin", "crypto offer", "nigerian prince",
    "congratulations you have been selected", "make money fast",
    "work from home offer", "100% free", "guaranteed income",
    "risk free offer", "special offer expires",
]

_bert_classifier = None
def _get_bert():
    global _bert_classifier
    if _bert_classifier is None:
        try:
            from transformers import pipeline
            _bert_classifier = pipeline(
                "text-classification",
                model="mrm8488/bert-tiny-finetuned-sms-spam-detection",
                truncation=True, max_length=512,
            )
        except Exception as e:
            print(f"[BERT] Load failed: {e}")
    return _bert_classifier

def detect_spam_bert(subject, body, sender):
    clf = _get_bert()
    if clf is None:
        return None, 0.0
    try:
        text = f"From: {sender}\nSubject: {subject}\n\n{body[:500]}"
        r = clf(text)[0]
        is_spam = r["label"].upper() in ("SPAM", "LABEL_1")
        score = r["score"]
        return is_spam, score if is_spam else 1 - score
    except Exception as e:
        print(f"[BERT] Inference error: {e}")
        return None, 0.0

def classify_email(subject, body, sender):
    is_spam_bert, score_bert = detect_spam_bert(subject, body, sender)

    text_lower = (subject + " " + body).lower()
    hits = [kw for kw in SPAM_KEYWORDS if kw in text_lower]
    is_spam_kw = len(hits) >= 2

    votes = []
    if is_spam_bert is not None:
        votes.append(is_spam_bert)
    votes.append(is_spam_kw)

    is_spam = sum(votes) > len(votes) / 2
    score = 0.0
    if score_bert:
        score += score_bert * 0.7
    score += min(len(hits) / 5, 1.0) * 0.3

    if is_spam:
        reason = "🤖 AI detected spam patterns"
        if hits:
            reason += f". Trigger words: {', '.join(hits[:4])}"
    else:
        reason = "✅ Looks legitimate — no spam indicators found"

    return ("Spam" if is_spam else "Not Spam"), round(score, 2), reason

# ─── IMAP HELPERS ─────────────────────────────────────────────────────────────

def decode_mime_header(value):
    if not value:
        return ""
    parts = decode_header(value)
    result = []
    for part, enc in parts:
        if isinstance(part, bytes):
            result.append(part.decode(enc or "utf-8", errors="replace"))
        else:
            result.append(str(part))
    return " ".join(result)

def get_email_body(msg):
    body = ""
    if msg.is_multipart():
        for part in msg.walk():
            ct = part.get_content_type()
            cd = str(part.get("Content-Disposition", ""))
            if ct == "text/plain" and "attachment" not in cd:
                try:
                    charset = part.get_content_charset() or "utf-8"
                    body = part.get_payload(decode=True).decode(charset, errors="replace")
                    break
                except Exception:
                    pass
            elif ct == "text/html" and not body and "attachment" not in cd:
                try:
                    charset = part.get_content_charset() or "utf-8"
                    html = part.get_payload(decode=True).decode(charset, errors="replace")
                    body = re.sub("<[^<]+?>", " ", html)
                except Exception:
                    pass
    else:
        try:
            charset = msg.get_content_charset() or "utf-8"
            body = msg.get_payload(decode=True).decode(charset, errors="replace")
        except Exception:
            body = str(msg.get_payload())
    return body.strip()

def fetch_emails_imap(email_addr, password, host="imap.gmail.com", limit=50):
    try:
        mail = imaplib.IMAP4_SSL(host)
        mail.login(email_addr, password)
        mail.select("inbox")

        _, data = mail.search(None, "ALL")
        ids = data[0].split()[-limit:]

        conn = get_db()
        blocked = {r["email"] for r in conn.execute("SELECT email FROM blocked_senders").fetchall()}

        new_count = 0
        for uid in reversed(ids):
            _, msg_data = mail.fetch(uid, "(RFC822)")
            raw = msg_data[0][1]
            msg = email.message_from_bytes(raw)

            subject    = decode_mime_header(msg.get("Subject", "(No Subject)"))
            from_full  = decode_mime_header(msg.get("From", ""))
            date_str   = msg.get("Date", "")
            msg_id     = msg.get("Message-ID", f"uid-{uid.decode()}").strip().strip("<>")

            sender_name = from_full
            sender_email_addr = ""
            m = re.match(r'^(.*?)\s*<(.+?)>$', from_full)
            if m:
                sender_name      = m.group(1).strip().strip('"') or m.group(2)
                sender_email_addr = m.group(2).strip()
            else:
                sender_email_addr = from_full.strip()

            existing = conn.execute("SELECT id FROM emails WHERE id=?", (msg_id,)).fetchone()
            if existing:
                continue

            body    = get_email_body(msg)
            preview = body[:120].replace("\n", " ")

            try:
                dt        = parsedate_to_datetime(date_str)
                timestamp = int(dt.timestamp())
                date_fmt  = dt.strftime("%b %d, %Y %H:%M")
            except Exception:
                timestamp = int(time.time())
                date_fmt  = datetime.now().strftime("%b %d, %Y %H:%M")

            folder = "inbox"
            if sender_email_addr in blocked or sender_name in blocked:
                folder = "blocked"

            ai_spam, spam_score, spam_reason = classify_email(subject, body, from_full)
            if folder == "inbox" and ai_spam == "Spam":
                folder = "spam"

            priority, _  = detect_priority(subject, body)
            sentiment     = detect_sentiment(subject, body)
            has_attach    = detect_attachment_issue(msg, body)

            conn.execute("""
                INSERT OR IGNORE INTO emails
                (id, sender, sender_email, subject, body, preview, date, timestamp,
                 unread, starred, folder, ai_spam, spam_score, spam_reason,
                 priority, sentiment, has_attachments)
                VALUES (?,?,?,?,?,?,?,?,1,0,?,?,?,?,?,?,?)
            """, (msg_id, sender_name, sender_email_addr, subject, body, preview,
                  date_fmt, timestamp, folder, ai_spam, spam_score, spam_reason,
                  priority, sentiment, has_attach))
            new_count += 1

        conn.commit()
        conn.close()
        mail.logout()
        return True, new_count

    except imaplib.IMAP4.error as e:
        return False, str(e)
    except Exception as e:
        return False, str(e)

# ─── BACKGROUND SYNC ──────────────────────────────────────────────────────────

sync_status = {"running": False, "last_sync": None, "message": "Not synced yet"}

def background_sync(email_addr, password):
    global sync_status
    while True:
        sync_status["running"] = True
        sync_status["message"] = "Syncing..."
        ok, result = fetch_emails_imap(email_addr, password)
        if ok:
            sync_status["last_sync"] = datetime.now().strftime("%H:%M:%S")
            sync_status["message"]   = f"Synced {result} new emails"
        else:
            sync_status["message"] = f"Sync error: {result}"
        sync_status["running"] = False
        time.sleep(30)

# ─── SMTP HELPERS ─────────────────────────────────────────────────────────────

IMAP_TO_SMTP = {
    "imap.gmail.com":         ("smtp.gmail.com", 587),
    "imap.yahoo.com":         ("smtp.mail.yahoo.com", 587),
    "imap-mail.outlook.com":  ("smtp-mail.outlook.com", 587),
    "imap.mail.me.com":       ("smtp.mail.me.com", 587),
}

def send_smtp(from_addr, password, to_addr, subject, body_text, imap_host="imap.gmail.com"):
    smtp_host, smtp_port = IMAP_TO_SMTP.get(imap_host, ("smtp.gmail.com", 587))
    msg = MIMEMultipart()
    msg["From"]    = from_addr
    msg["To"]      = to_addr
    msg["Subject"] = subject
    msg.attach(MIMEText(body_text, "plain"))
    server = smtplib.SMTP(smtp_host, smtp_port, timeout=30)
    server.ehlo()
    server.starttls()
    server.login(from_addr, password)
    server.sendmail(from_addr, to_addr, msg.as_string())
    server.quit()

# ─── ROUTES ───────────────────────────────────────────────────────────────────

@app.route("/")
def index():
    return render_template("index.html")

# ── Auth ──────────────────────────────────────────────────────────────────────

@app.route("/api/login", methods=["POST"])
def login():
    data  = request.json
    email_addr = data.get("email", "").strip()
    password   = data.get("password", "").strip()
    host       = data.get("host", "imap.gmail.com")

    if not email_addr or not password:
        return jsonify({"ok": False, "error": "Email and password required"})

    ok, result = fetch_emails_imap(email_addr, password, host, limit=20)
    if not ok:
        return jsonify({"ok": False, "error": str(result)})

    session["email"]    = email_addr
    session["password"] = password
    session["host"]     = host

    conn = get_db()
    conn.execute("INSERT OR REPLACE INTO settings VALUES ('email',?)",    (email_addr,))
    conn.execute("INSERT OR REPLACE INTO settings VALUES ('password',?)", (password,))
    conn.execute("INSERT OR REPLACE INTO settings VALUES ('host',?)",     (host,))
    conn.commit()
    conn.close()

    t = threading.Thread(target=background_sync, args=(email_addr, password), daemon=True)
    t.start()

    return jsonify({"ok": True, "email": email_addr})

@app.route("/api/logout", methods=["POST"])
def logout():
    session.clear()
    return jsonify({"ok": True})

# ── Email list / detail ────────────────────────────────────────────────────────

@app.route("/api/emails")
def get_emails():
    folder = request.args.get("folder", "inbox")
    search = request.args.get("q", "").strip()
    conn   = get_db()
    blocked = {r["email"] for r in conn.execute("SELECT email FROM blocked_senders").fetchall()}

    if search:
        rows = conn.execute("""
            SELECT * FROM emails
            WHERE folder=? AND (subject LIKE ? OR sender LIKE ? OR preview LIKE ?)
            ORDER BY timestamp DESC
        """, (folder, f"%{search}%", f"%{search}%", f"%{search}%")).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM emails WHERE folder=? ORDER BY priority DESC, timestamp DESC",
            (folder,)
        ).fetchall()

    emails = [dict(r) | {"is_blocked": r["sender_email"] in blocked,
                          "unread": bool(r["unread"]), "starred": bool(r["starred"])}
              for r in rows]

    counts = {}
    for f in ("inbox", "spam", "trash", "blocked"):
        counts[f] = conn.execute("SELECT COUNT(*) as c FROM emails WHERE folder=?", (f,)).fetchone()["c"]
    unread = conn.execute("SELECT COUNT(*) as c FROM emails WHERE folder='inbox' AND unread=1").fetchone()["c"]
    conn.close()

    return jsonify({"emails": emails, "counts": counts, "unread": unread})

@app.route("/api/email/<email_id>")
def get_email(email_id):
    conn = get_db()
    row  = conn.execute("SELECT * FROM emails WHERE id=?", (email_id,)).fetchone()
    if not row:
        return jsonify({"error": "Not found"}), 404
    conn.execute("UPDATE emails SET unread=0 WHERE id=?", (email_id,))
    conn.commit()
    conn.close()
    return jsonify(dict(row))

# ── Actions ───────────────────────────────────────────────────────────────────

@app.route("/api/star/<email_id>",    methods=["POST"])
def star_email(email_id):
    conn = get_db()
    row  = conn.execute("SELECT starred FROM emails WHERE id=?", (email_id,)).fetchone()
    val  = 0 if row and row["starred"] else 1
    conn.execute("UPDATE emails SET starred=? WHERE id=?", (val, email_id))
    conn.commit(); conn.close()
    return jsonify({"ok": True, "starred": bool(val)})

@app.route("/api/spam/<email_id>",    methods=["POST"])
def mark_spam(email_id):
    conn = get_db()
    conn.execute("UPDATE emails SET folder='spam', ai_spam='Spam' WHERE id=?", (email_id,))
    conn.commit(); conn.close()
    return jsonify({"ok": True})

@app.route("/api/not_spam/<email_id>", methods=["POST"])
def mark_not_spam(email_id):
    conn = get_db()
    conn.execute("UPDATE emails SET folder='inbox', ai_spam='Not Spam' WHERE id=?", (email_id,))
    conn.commit(); conn.close()
    return jsonify({"ok": True})

@app.route("/api/delete/<email_id>",  methods=["POST"])
def delete_email(email_id):
    conn = get_db()
    conn.execute("UPDATE emails SET folder='trash' WHERE id=?", (email_id,))
    conn.commit(); conn.close()
    return jsonify({"ok": True})

@app.route("/api/restore/<email_id>", methods=["POST"])
def restore_email(email_id):
    conn = get_db()
    conn.execute("UPDATE emails SET folder='inbox' WHERE id=?", (email_id,))
    conn.commit(); conn.close()
    return jsonify({"ok": True})

@app.route("/api/permanent_delete/<email_id>", methods=["POST"])
def permanent_delete(email_id):
    conn = get_db()
    conn.execute("DELETE FROM emails WHERE id=?", (email_id,))
    conn.commit(); conn.close()
    return jsonify({"ok": True})

@app.route("/api/block", methods=["POST"])
def block_sender():
    data = request.json
    conn = get_db()
    se   = data.get("sender_email", "") or data.get("sender", "")
    conn.execute("INSERT OR REPLACE INTO blocked_senders VALUES (?,?,?)",
                 (se, data.get("sender", ""), datetime.now().isoformat()))
    conn.execute("UPDATE emails SET folder='blocked' WHERE sender_email=? OR sender=?",
                 (se, data.get("sender", "")))
    conn.commit(); conn.close()
    return jsonify({"ok": True})

@app.route("/api/unblock", methods=["POST"])
def unblock_sender():
    se   = request.json.get("sender_email", "")
    conn = get_db()
    conn.execute("DELETE FROM blocked_senders WHERE email=?", (se,))
    conn.execute("UPDATE emails SET folder='inbox' WHERE sender_email=? AND folder='blocked'", (se,))
    conn.commit(); conn.close()
    return jsonify({"ok": True})

@app.route("/api/blocked_senders")
def get_blocked_senders():
    conn = get_db()
    rows = conn.execute("SELECT * FROM blocked_senders ORDER BY blocked_at DESC").fetchall()
    conn.close()
    return jsonify({"senders": [dict(r) for r in rows]})

@app.route("/api/sync",        methods=["POST"])
def manual_sync():
    email_addr = setting_get("email")
    password   = setting_get("password")
    host       = setting_get("host", "imap.gmail.com")
    if not email_addr or not password:
        return jsonify({"ok": False, "error": "Not logged in"})
    ok, result = fetch_emails_imap(email_addr, password, host, limit=30)
    return jsonify({"ok": ok, "result": str(result)})

@app.route("/api/sync_status")
def get_sync_status():
    return jsonify(sync_status)

# ── AI Features ───────────────────────────────────────────────────────────────

STYLE_PROMPTS = {
    "formal": (
        "Write a formal, polished reply. Use 'Dear [Sender Name],' as opening "
        "and 'Yours sincerely,' as closing. Be concise and professional."
    ),
    "friendly": (
        "Write a warm, friendly reply. Use a casual, personable tone. "
        "Keep it upbeat and conversational. End with 'Cheers!' or 'Best!'"
    ),
    "short": (
        "Write a very brief reply in 1-3 sentences maximum. "
        "Be direct and to the point. No lengthy explanations."
    ),
    "professional": (
        "Write a professional, clear reply. Open with 'Thank you for your email.' "
        "Be helpful and precise. Close with 'Kind regards,'"
    ),
}

@app.route("/api/generate_reply", methods=["POST"])
def generate_reply():
    data      = request.json
    email_id  = data.get("email_id")
    style     = data.get("style", "professional")
    extra     = data.get("custom_text", "").strip()

    conn = get_db()
    row  = conn.execute("SELECT * FROM emails WHERE id=?", (email_id,)).fetchone()
    conn.close()
    if not row:
        return jsonify({"ok": False, "error": "Email not found"})

    style_instr = STYLE_PROMPTS.get(style, STYLE_PROMPTS["professional"])
    system = f"""{style_instr}

Additional rules:
- Do NOT include placeholders like [Your Name] or [Recipient Name]
- Write only the email body — no subject line
- Be concise and address the email content specifically
- If the email is promotional/marketing, reply politely declining or acknowledging"""

    user_msg = (
        f"Reply to this email:\n\n"
        f"From: {row['sender']} <{row['sender_email']}>\n"
        f"Subject: {row['subject']}\n"
        f"Body:\n{row['body'][:1500]}"
    )
    if extra:
        user_msg += f"\n\nKey points I want to include: {extra}"

    reply, err = call_claude([{"role": "user", "content": user_msg}], system=system, max_tokens=512)
    if err:
        return jsonify({"ok": False, "error": err})
    return jsonify({"ok": True, "reply": reply})


@app.route("/api/reply_suggestions", methods=["POST"])
def reply_suggestions():
    email_id = request.json.get("email_id")
    conn = get_db()
    row  = conn.execute("SELECT * FROM emails WHERE id=?", (email_id,)).fetchone()
    conn.close()
    if not row:
        return jsonify({"ok": False, "error": "Email not found"})

    system = (
        "You are an email assistant. Suggest exactly 3 different short quick-reply options "
        "for the email. Each must be 1-2 sentences max. "
        "Return ONLY a valid JSON array of 3 strings, nothing else. "
        "No markdown, no preamble. Example: [\"Got it!\", \"I'll check.\", \"Can we reschedule?\"]"
    )
    user_msg = (
        f"Suggest 3 quick reply options for:\n"
        f"From: {row['sender']}\nSubject: {row['subject']}\n{row['body'][:600]}"
    )
    result, err = call_claude([{"role": "user", "content": user_msg}], system=system, max_tokens=256)
    if err:
        return jsonify({"ok": False, "error": err})

    try:
        clean = result.strip().lstrip("```json").lstrip("```").rstrip("```").strip()
        suggestions = json.loads(clean)
        if not isinstance(suggestions, list):
            raise ValueError
        suggestions = [str(s) for s in suggestions[:3]]
    except Exception:
        suggestions = [
            "Thank you for your email, I'll get back to you shortly.",
            "I've received this and will review it soon.",
            "Could you please provide more details?"
        ]
    return jsonify({"ok": True, "suggestions": suggestions})


@app.route("/api/summarize", methods=["POST"])
def summarize_email():
    email_id = request.json.get("email_id")
    conn = get_db()
    row  = conn.execute("SELECT * FROM emails WHERE id=?", (email_id,)).fetchone()
    conn.close()
    if not row:
        return jsonify({"ok": False, "error": "Email not found"})

    if row["summary"]:
        return jsonify({"ok": True, "summary": row["summary"]})

    if len(row["body"]) < 150:
        return jsonify({"ok": True, "summary": "This email is too short to summarize."})

    system = (
        "You are an email summarizer. Write a concise 2-3 sentence summary "
        "covering the main point, any action items, and the tone of the email."
    )
    user_msg = (
        f"Summarize:\nFrom: {row['sender']}\nSubject: {row['subject']}\n\n{row['body'][:2500]}"
    )
    summary, err = call_claude([{"role": "user", "content": user_msg}], system=system, max_tokens=200)
    if err:
        return jsonify({"ok": False, "error": err})

    conn = get_db()
    conn.execute("UPDATE emails SET summary=? WHERE id=?", (summary, email_id))
    conn.commit(); conn.close()
    return jsonify({"ok": True, "summary": summary})


@app.route("/api/send_reply", methods=["POST"])
def send_reply():
    data       = request.json
    email_id   = data.get("email_id")
    reply_text = data.get("reply_text", "").strip()

    if not reply_text:
        return jsonify({"ok": False, "error": "Reply text is empty"})

    from_addr = setting_get("email")
    password  = setting_get("password")
    imap_host = setting_get("host", "imap.gmail.com")

    conn = get_db()
    row  = conn.execute("SELECT * FROM emails WHERE id=?", (email_id,)).fetchone()
    conn.close()

    if not row or not from_addr or not password:
        return jsonify({"ok": False, "error": "Missing credentials or email not found"})

    to_addr = row["sender_email"] or row["sender"]
    subject = f"Re: {row['subject']}"

    try:
        send_smtp(from_addr, password, to_addr, subject, reply_text, imap_host)
        return jsonify({"ok": True, "message": f"✅ Reply sent to {to_addr}"})
    except smtplib.SMTPAuthenticationError:
        return jsonify({"ok": False, "error": "SMTP auth failed — check your App Password in settings"})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)})

# ── AI Settings ───────────────────────────────────────────────────────────────

@app.route("/api/ai_settings", methods=["GET"])
def get_ai_settings():
    return jsonify({
        "groq_api_key": setting_get("groq_api_key", ""),
        "auto_reply_enabled": setting_get("auto_reply_enabled", "false"),
        "default_reply_style": setting_get("default_reply_style", "professional"),
        "has_key": bool(get_api_key()),
    })

@app.route("/api/ai_settings", methods=["POST"])
def save_ai_settings():
    data = request.json
    if "groq_api_key" in data:
        setting_set("groq_api_key", data["groq_api_key"])
    if "auto_reply_enabled" in data:
        setting_set("auto_reply_enabled", str(data["auto_reply_enabled"]).lower())
    if "default_reply_style" in data:
        setting_set("default_reply_style", data["default_reply_style"])
    return jsonify({"ok": True})

# ─────────────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    init_db()
    print("\n" + "=" * 55)
    print("  📧  Gmail AI Security System  — Enhanced v2")
    print("=" * 55)
    print("  🌐  http://localhost:5000")
    print("  🤖  Using Groq API (FREE — llama-3.1-8b-instant)")
    print("  ⚙️   Get your free key at: https://console.groq.com")
    print("  ✅  Free: 14,400 req/day · 30 req/min · No credit card needed")
    print("  ⚙️   Set GROQ_API_KEY env var OR use AI Settings in the sidebar")
    print("=" * 55 + "\n")
    app.run(debug=True, port=5000)
