# 📧 Gmail AI Security System — Enhanced v2

Smart Gmail client with AI spam detection + AI-powered replies.
**Ollama REMOVED** — uses lightweight Anthropic Claude API instead.

---

## ✅ New Features in v2

| Feature | Description |
|---------|-------------|
| ✨ **AI Reply** | Generate context-aware email replies |
| 🎨 **Reply Styles** | Formal / Friendly / Short / Professional |
| 🤖 **Auto-Reply Toggle** | ON/OFF in topbar — AI suggests reply on open |
| 💬 **Reply Suggestions** | 3 quick-reply chip buttons per email |
| 📄 **Email Summary** | Summarize long emails in 2-3 sentences |
| 😠😊 **Sentiment Analysis** | Detect angry / positive / neutral tone |
| 🚨 **Priority Detection** | Highlight urgent emails with red border |
| 📎 **Attachment Warning** | Alert if "see attached" but no file found |
| 🎤 **Speech-to-Text** | Dictate your reply key points by voice |
| 🤖 **Spam Explanation** | See exactly WHY an email was flagged |

---

## 🚀 Quick Setup

### Step 1 — Install Python dependencies
```bash
pip install -r requirements.txt
```

### Step 2 — Get Anthropic API Key (for AI features)
1. Sign up at https://console.anthropic.com
2. Create an API key
3. Either set the environment variable:
   ```bash
   export ANTHROPIC_API_KEY=sk-ant-api03-...
   ```
   OR paste it into the **AI Settings** panel in the sidebar after login.

> The app uses **claude-haiku** (cheapest, fastest model) — very affordable.

### Step 3 — Gmail App Password
1. Google Account → Security → Enable 2-Step Verification
2. https://myaccount.google.com/apppasswords → Generate password for "Mail"
3. Use the 16-character password as your app password

### Step 4 — Run
```bash
python app.py
```
Open: **http://localhost:5000**

---

## 🎤 Speech-to-Text for Replies
1. Open an email → click **↩️ Reply**
2. Click **🎤 Speak** button
3. Dictate the key points you want to say
4. Click **✨ Generate AI Reply** — Claude writes the full reply using your spoken points
5. Edit if needed → **📤 Send Reply**

> Speech recognition requires **Chrome** or **Edge** browser.

---

## 🤖 AI Reply Styles

| Style | When to use |
|-------|------------|
| 💼 Professional | Business emails, colleagues |
| 🎩 Formal | Legal, official, formal requests |
| 😊 Friendly | Personal, casual acquaintances |
| ⚡ Short | Quick confirmations, busy schedules |

---

## 🚨 Priority Detection

Emails with these words are highlighted with an orange border:
- urgent, ASAP, immediately, deadline, critical
- time-sensitive, action required, due today, overdue, emergency

---

## 🗂 File Structure
```
gmail_ai/
├── app.py              ← Flask backend (enhanced)
├── templates/
│   └── index.html      ← Frontend UI (enhanced)
├── requirements.txt    ← Python dependencies
├── README.md
└── emails.db           ← Created automatically on first run
```

---

## ⚠️ Notes
- Ollama has been **removed** — system will run much lighter
- BERT model still used for spam detection (~17MB, downloads once)
- All email data stored locally in `emails.db`
- Anthropic API calls are made only when you use AI features (reply, summarize, etc.)
