# ጓደኛ (Buddy) — Deployment Guide for Render

A full-stack AI virtual friend app. Users sign up, create a custom AI personality, and chat with it — **the conversation memory persists forever**, even if the user returns months later.

---

## Architecture (What was rewritten & why)

| Old problem | Fix applied |
|---|---|
| `MemorySaver` stored chat in RAM — lost on every restart | Chat history is now stored in PostgreSQL (`ChatMessage` table) |
| LangSmith API key was a hard requirement | Removed completely — not needed |
| JWT tokens expired in 30 min | Tokens now last **90 days** so users stay logged in |
| Frontend hardcoded to Netlify + separate backend URL | Single Render service serves both frontend and API (`/api/*`) |
| Redis needed for token blacklist | Token blacklist is now a `RevokedToken` DB table |
| `server.js` Node proxy | Removed — FastAPI now serves the static HTML directly |

---

## Project Structure

```
guadegna/
├── api.py              ← FastAPI backend (the whole app)
├── requirements.txt    ← Python dependencies
├── render.yaml         ← Render Blueprint (one-click deploy)
├── .env.example        ← Local dev reference
├── .gitignore
└── static/
    └── index.html      ← Frontend (served by FastAPI)
```

---

## Step 1 — Get a Google Gemini API Key

1. Go to **https://aistudio.google.com/app/apikey**
2. Click **"Create API key"**
3. Copy the key — you'll need it in Step 3

---

## Step 2 — Push code to GitHub

1. Create a new repository on GitHub (can be private)
2. Push the project:

```bash
cd guadegna
git init
git add .
git commit -m "Initial commit"
git branch -M main
git remote add origin https://github.com/YOUR_USERNAME/guadegna-buddy.git
git push -u origin main
```

---

## Step 3 — Deploy on Render (Option A: Blueprint — Easiest)

The `render.yaml` file sets up everything automatically.

1. Go to **https://dashboard.render.com**
2. Click **"New +"** → **"Blueprint"**
3. Connect your GitHub account and select the `guadegna-buddy` repository
4. Render will detect `render.yaml` and show you:
   - A **Web Service** (`guadegna-buddy`)
   - A **PostgreSQL database** (`guadegna-db`)
5. You'll see a prompt for environment variables — fill in:
   - `GOOGLE_API_KEY` → paste your key from Step 1
   - `SECRET_KEY` → Render auto-generates this ✅
   - `DATABASE_URL` → Render auto-fills from the DB ✅
6. Click **"Apply"**
7. Wait ~3–5 minutes for the build to finish
8. Click the URL Render gives you — your app is live! 🎉

---

## Step 3 — Deploy on Render (Option B: Manual — More control)

### 3a. Create the PostgreSQL database first

1. In Render dashboard → **"New +"** → **"PostgreSQL"**
2. Name it `guadegna-db`
3. Choose **Free** plan
4. Click **"Create Database"**
5. Copy the **"Internal Database URL"** from the Info tab

### 3b. Create the Web Service

1. **"New +"** → **"Web Service"**
2. Connect your GitHub repo
3. Fill in settings:

| Field | Value |
|---|---|
| **Name** | `guadegna-buddy` |
| **Runtime** | `Python 3` |
| **Build Command** | `pip install -r requirements.txt` |
| **Start Command** | `uvicorn api:app --host 0.0.0.0 --port $PORT` |
| **Plan** | Free (or Starter for no sleep) |

4. Under **Environment Variables**, add:

| Key | Value |
|---|---|
| `GOOGLE_API_KEY` | Your key from Step 1 |
| `SECRET_KEY` | Click "Generate" or paste a random string |
| `DATABASE_URL` | The Internal Database URL from Step 3a |

5. Click **"Create Web Service"**
6. Wait for deployment to complete
7. Visit the URL — you're live! 🎉

---

## Step 4 — Verify it works

1. Open the app URL
2. Click **Signup** — create an account
3. Name your buddy and describe their personality
4. Chat with your buddy
5. **Close the browser** — come back tomorrow, log in, and your full conversation history will be there

---

## Important notes

### Free plan limitations
- Render Free tier **spins down** after 15 minutes of inactivity
- The first request after spin-down takes ~30 seconds (cold start)
- Upgrade to **Starter ($7/month)** to keep the service always running

### Free PostgreSQL limitations
- Render free PostgreSQL databases **expire after 90 days**
- Upgrade to a paid DB or use [Supabase free tier](https://supabase.com) for permanent free storage
- To use Supabase: create a project, copy the connection string, and set it as `DATABASE_URL`

### Persistent memory — how it works
Every message (both yours and the buddy's) is saved to PostgreSQL with a timestamp. When you come back after weeks or months and log in, the app loads your full conversation history and sends the last 40 messages as context to Gemini, so your buddy remembers everything.

### Changing your buddy's personality
Currently the personality is set once and stored permanently. If you want to allow personality changes, you'd add a settings page — let me know if you want that added!

---

## Local development

```bash
# 1. Install dependencies
pip install -r requirements.txt

# 2. Copy env file and fill in values
cp .env.example .env
# Edit .env with your GOOGLE_API_KEY, SECRET_KEY, and a local PostgreSQL DATABASE_URL

# 3. Make sure PostgreSQL is running locally, then:
python -c "from api import create_db_and_tables; create_db_and_tables()"

# 4. Start the server
uvicorn api:app --reload --port 8000

# 5. Open http://localhost:8000
```

---

## Troubleshooting

| Problem | Fix |
|---|---|
| Build fails: `ModuleNotFoundError` | Check `requirements.txt` is in the root directory |
| `DATABASE_URL` error on startup | Make sure the DB is created first and the URL is set correctly |
| App loads but login fails | Check `SECRET_KEY` is set in environment variables |
| Buddy doesn't respond | Check `GOOGLE_API_KEY` is valid and has Gemini API access |
| History not loading after login | The `ChatMessage` table may not have been created — check the startup logs |
| 500 error on chat | Check Render logs: Dashboard → your service → Logs tab |
