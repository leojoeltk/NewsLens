# NewsLens

NewsLens is a transparent news-reading and multi-source comparison application built with Python Flask, Supabase (PostgreSQL + Auth + RLS), Chart.js, BeautifulSoup, NLTK, TextBlob, `langdetect`, `scikit-learn`, and an optional AI provider adapter. It summarizes articles, highlights clickable language signals, compares 2–5 articles side by side, and answers grounded questions while keeping original sources and disclaimers visible.

Automated analysis can be incomplete or wrong; NewsLens does **not** establish factual truth, political stance, or editorial bias.

## Architecture

- `app.py` — Flask app factory, CSRF/session security, auth gates, HTML & JSON endpoints (`/`, `/studio`, `/showcase`, `/about`, `/analyze`, `/compare`, `/compare-related`, `/demo-seed`, `/article/<id>`, `/comparison/<id>`, `/api/analyze`, `/api/compare`, `/api/history`, `/api/publisher-research`, `/api/explain-sentence`, `/api/qa`, `/api/dashboard`, `/api/report`, `/api/contact`, `/api/health`, `/export.json`, `/export.csv`, `/export.pdf`, `/report/<id>.pdf`).
- `newslens/config.py` — Environment configuration and `.env` loader.
- `newslens/auth.py` — Supabase Auth REST client (`signup`, `signin`, `signout`, token refresh, backend `/auth/v1/user` verification) + CSRF helpers.
- `newslens/db.py` — Persistence layer: `SupabaseStore` (forwarding the authenticated user's JWT to PostgREST so PostgreSQL RLS enforces row ownership) and `SQLiteStore` fallback when Supabase is not configured.
- `newslens/ai_provider.py` — Configurable AI adapter supporting `openai`, `gemini`, `openai_compatible`, or `none`.
- `newslens/extractor.py` — SSRF-safe public URL validation, `robots.txt` checking, BeautifulSoup article & metadata extraction (respecting HTTP access blocks), Google News RSS search, and sensitive-content screening.
- `newslens/research.py` — Optional Brave Search API publisher research adapter (ownership & funding, editorial standards, corrections policies, and independent assessments) returning candidate references without fabricating reliability scores.
- `newslens/nlp.py` — Language detection, unsupported-language gating, reading time & Flesch complexity estimate, TextBlob tone signal + framing signal-word cues, clickable sentence highlighting & explanations, event timeline, claims, Trust Score transparency heuristic, and optional spaCy NER.
- `newslens/intelligence.py` — Multi-source comparison (TF-IDF cosine + Jaccard + optional AI semantic estimate), discrepancy/claim candidate extraction, topic clustering, dashboard analytics, and grounded Q&A.
- `newslens/reports.py` — Formula-safe CSV, JSON, single-article ReportLab PDF, and combined multi-article portfolio PDF exports.
- `supabase/migrations/001_initial_schema.sql` — PostgreSQL schema (`user_profiles`, `analyses`, `comparisons`, `feedback`) and Row Level Security policies.

## Local Setup

Requires Python 3.10+.

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
Copy-Item .env.example .env
python app.py
```

Open `http://127.0.0.1:5000`.

### Optional spaCy Named-Entity Model

```powershell
pip install -r requirements-optional.txt
python -m spacy download en_core_web_sm
```

When spaCy and an AI provider are both absent, entity extraction clearly reports as unavailable and never invents entities.

## Environment Variables

See `.env.example` for all supported variables:

| Variable | Purpose |
| --- | --- |
| `NEWSLENS_SECRET_KEY` | Flask session signing key (use a long random string in production) |
| `NEWSLENS_DEBUG` | Set `1` for local development only (`0` default) |
| `NEWSLENS_DB_PATH` | SQLite fallback path when `SUPABASE_URL` is unset |
| `SUPABASE_URL` | Your Supabase project URL (`https://<ref>.supabase.co`) |
| `SUPABASE_ANON_KEY` | Supabase project anon/public key (kept server-side in Flask; never expose a service-role key to the browser) |
| `AI_PROVIDER` | `none` (default), `openai`, `gemini`, or `openai_compatible` |
| `AI_API_KEY` | API key for the configured AI provider |
| `AI_MODEL` | Model name (e.g. `gpt-4o-mini`, `gemini-2.5-flash`) |
| `AI_BASE_URL` | Base URL for `openai_compatible` endpoints (e.g. Ollama `http://127.0.0.1:11434/v1`) |
| `AI_TIMEOUT_SECONDS` | Request timeout in seconds (default `20`) |
| `NEWSLENS_SPACY_MODEL` | Optional spaCy model name (`en_core_web_sm` default) |
| `BRAVE_SEARCH_API_KEY` | Optional Brave Search API key for publisher evidence lookup (server-side only) |

## Supabase Database & RLS Setup

1. Create a Supabase project and open the **SQL Editor**.
2. Run [supabase/migrations/001_initial_schema.sql](supabase/migrations/001_initial_schema.sql).
3. Put `SUPABASE_URL` and `SUPABASE_ANON_KEY` into `.env` and restart Flask.
4. Every user's analyses, comparisons, and feedback are verified via Supabase Auth on the backend and isolated via `auth.uid() = user_id` RLS policies.

## Privacy, Limitations, and Disclaimers

- **Tone & Sentiment**: TextBlob (or an AI model) measures language polarity, **not** political stance, bias, or factual accuracy. Non-English articles disable English-only sentiment and readability models unless an AI provider is configured.
- **Trust Score (transparency estimate)**: Assesses 5 weighted transparency signals (100 points total), marking each **Found**, **Not found**, or **Unable to assess**, and reporting assessment coverage (e.g., `"4 of 5 signals assessed"`). If fewer than 3 of 5 signals can be assessed, NewsLens displays **Insufficient information** instead of a numeric score. Trust Score never uses tone, sentiment, political stance, or source popularity, and does not prove whether an article is true or false:
  - **20 pts:** Author, publisher, and publication date are identified
  - **20 pts:** Sources and quotations are clearly attributed
  - **25 pts:** Links to supporting evidence, such as reports, data, or primary documents
  - **25 pts:** Key claims are corroborated by independent articles that have been analyzed (full-text comparison; headlines/snippets are not counted and syndicated/duplicate copies are excluded)
  - **10 pts:** The publisher’s correction or editorial policy is available
- **Comparisons & Discrepancies**: Similarity scores (TF-IDF cosine or AI estimate) do not mean agreement. Numerical discrepancies and contradiction candidates require human verification against linked sources.
- **Sensitive Content**: Under-18 mode filters flagged articles, comparisons, discovery results, exports, and thumbnails on both backend and frontend. Age selection is self-declared and is not identity verification; keyword matching can miss or misclassify content.
- **Team Members**: Prototype repository—add team member names in this section and `templates/about.html` before presentation.

## Feature Readiness Checklist

### Works Immediately (Zero Credentials Required)
- Responsive light/dark UI, navigation, and dedicated `/about` documentation page
- Paste article text or extract public HTML articles via BeautifulSoup (with SSRF protection and clear access-block error messages)
- Language detection (`langdetect`) with explicit unsupported-language gating
- Local extractive summarization, key points, reading time, Flesch reading complexity, keywords, claim cues, event timeline, Trust Score breakdown, and TextBlob tone signal
- Clickable smart-highlighted sentences with grounded local heuristic explanations
- Multi-source comparison (2–5 articles) with comparison table, side-by-side summaries, TF-IDF vector similarity matrix/heatmap, shared/unique terms, numerical discrepancy candidates, claim comparison, and observable media-perspective fingerprints
- Grounded Q&A with extractive passage lookup fallback and verbatim citations
- Chart.js dashboard charts (tone, sources, keywords, topic clusters, entity co-mentions when NER active, recent-article similarity heatmap)
- Local SQLite persistence, search/tone/favorite filtering, CSV/JSON/ReportLab PDF exports, feedback/issue reporting, and under-18 content filtering across analysis/history/comparisons/exports

### Requires Supabase Credentials (`SUPABASE_URL`, `SUPABASE_ANON_KEY`, and Migration SQL)
- Multi-user Supabase Auth sign-up, sign-in, sign-out, and backend token verification
- Per-user PostgreSQL persistence enforced by Row Level Security (`auth.uid() = user_id`)

### Requires External AI Provider or Network Access
- **AI Provider (`AI_PROVIDER`, `AI_API_KEY`, `AI_MODEL`)**: AI-assisted summaries, multilingual analysis, AI-generated sentence explanations, AI comparison synthesis & semantic similarity estimates, AI entity extraction (alternative to local spaCy), and synthesized grounded Q&A
- **spaCy (`requirements-optional.txt` + `en_core_web_sm`)**: Local named-entity recognition and entity relationship co-mention charts
- **Internet Access**: Fetching public article URLs and Google News RSS related/discovery stories
