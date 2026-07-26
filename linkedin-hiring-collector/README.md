# 🎯 LinkedIn Hiring Post Collector (India AI/ML/Python)

A content-first pipeline that deeply scrolls LinkedIn search results for
configurable roles, saves complete hiring posts while collection is running,
strictly validates recruiter emails, removes non-India and candidate
self-promotion posts, deduplicates by post content, and exports JSON, JSONL,
and CSV for the existing mail-writing system.

---

## 🏗️ Architecture Overview

```text
roles.txt
    │
    ├── past 24 hours: target 100 unique posts per role
    └── past 7 days:   target 150 unique posts per role
             │
             ▼
LinkedIn Playwright collector
  • captures visible cards after every scroll
  • verifies target reached or natural feed exhaustion
  • atomically checkpoints raw and qualified JSON/CSV
             │
             ▼
Strict processing
  • candidate/open-to-work rejection
  • India inclusion and foreign-market exclusion
  • role match and validated email requirement
  • stable content-fingerprint deduplication
             │
             ▼
SQLite history + JSON/JSONL/CSV mail queues
```

---

## ⚡ Quick Setup Guide

### 1. Prerequisites
- Python 3.10+ installed
- A LinkedIn account signed into the dedicated Playwright Chrome profile

### 2. Installation
Navigate to the project folder and install dependencies:
```bash
cd "d:\New folder\linkedin-hiring-collector"
pip install -r requirements.txt
```

### 3. Local LinkedIn login

Run `python setup_playwright.py` once and sign in inside the opened Chrome
window. The saved browser profile is reused by later local runs; no cookie
needs to be copied into source code.

---

## 🚀 Running the Collector

### Run All Tiers (Default)
```bash
python main.py
```

### Run Only Specific Tiers
```bash
# Run the local Playwright collector only
python main.py --source local

# Run the Voyager collector only
python main.py --source voyager

# Run the Apify collector only
python main.py --source apify
```

### First Local Playwright Run

Create the dedicated Chrome profile and log in to LinkedIn before running the
local collector:

```bash
python setup_playwright.py
```

The local collector processes every active search role to either:

- 100 unique cards for `past-24h`,
- 150 unique cards for `past-week`, or
- verified feed exhaustion after five consecutive stable checks of bottom
  position, final resting position, scroll height, final-card fingerprints,
  and the absence of newly loaded posts.

The final resting position is compared across checks, so LinkedIn's small
`scrollIntoView` bounce cannot reset the counter. A ten-check no-growth
fail-safe prevents endless looping if browser geometry continues to jitter.

It captures cards after every scroll so virtualized results are not lost.
Every growth cycle atomically updates a JSON checkpoint containing both raw
and qualified posts, plus raw and qualified CSV files under
the current run's `checkpoints/` directory. Pressing `Ctrl+C` closes Chrome,
returns the partial records to the main pipeline, writes the normal mail
outputs, and skips the remaining phase. A compact per-query run report is
written to the current run's `diagnostics/` directory. Direct post URLs are
read passively from card metadata when available. If
`PLAYWRIGHT_RESOLVE_POST_URLS` is explicitly enabled, it can also use
LinkedIn's visible **Copy link to post** action. It never substitutes an author
profile or generic company page for a post URL.

If a process is force-stopped after atomic checkpoints were written, resume
the same timestamped run without repeating its completed phase:

```bash
python resume_run.py "output/runs/YYYY-MM-DD_HH-MM-SS"
```

Atomic file replacements retry brief Windows or antivirus locks rather than
restarting an entire role.

The relevant settings are in `config.py`:

```python
PLAYWRIGHT_TARGET_POSTS_24H = 100
PLAYWRIGHT_TARGET_POSTS_7D = 150
PLAYWRIGHT_MAX_CYCLES = 250
PLAYWRIGHT_END_CONFIRMATIONS = 5
PLAYWRIGHT_GROWTH_TIMEOUT_SEC = 4.0
PLAYWRIGHT_QUERY_RETRIES = 1
PLAYWRIGHT_RESOLVE_POST_URLS = False
PLAYWRIGHT_URL_RESOLUTION_ATTEMPTS = 3
```

### Role Configuration and Selection

Edit `roles.txt` to change the Boolean searches. A line beginning with `#` is
disabled. Six role searches are active initially; comment out five of them to
run only the remaining role without changing Python code.

```bash
# Show active roles and their numbers
python main.py --list-roles

# Run all active roles from roles.txt
python main.py --source local --roles all

# Run active role numbers 1 and 4 only
python main.py --source local --roles 1,4

# Select from a terminal prompt
python main.py --source local --interactive-roles
```

To prove one configured role without running both phases:

```bash
python -m collectors.playwright_collector --query-index 1 --timeframe past-24h
```

The main pipeline creates one folder for each execution:

```text
output/runs/2026-07-26_14-35-42/
```

It writes mail queues for each timeframe in all three formats inside that
folder:

- `mail_queue_24h.json`, `.jsonl`, and `.csv`
- `mail_queue_7d.json`, `.jsonl`, and `.csv`

Each record is one complete, independent input for a mail-writing system and
contains the full hiring post, validated recipient email, author/context,
detected role, trust flags, stable `post_key`, and an optional LinkedIn
`post_url`. A permalink is not required.

Before entering these outputs, a post must:

- describe hiring rather than a candidate who is “open to work”;
- contain a syntactically validated, non-placeholder email address;
- mention India or an Indian city such as Mumbai, Delhi, Bengaluru, Hyderabad,
  Pune, Chennai, or Noida;
- not mention configured foreign markets such as USA, Canada, UK, Australia,
  Germany, Netherlands, Ireland, Switzerland, or Kuwait;
- match a configured AI/ML/data/Python role;
- not duplicate a post already seen in this run or in the SQLite history.

### Persistent duplicate history

`storage/leads.db` remains outside dated run folders and remembers every
inspected post, including rejected posts. Tomorrow's overlapping seven-day
search therefore writes only newly discovered posts.

Only definite duplicates are skipped:

- the same LinkedIn activity/post ID; or
- when no activity ID is available, exactly the same normalized full text
  from the same reliable author profile/name.

Similarity alone never removes a post. A reused template with a different
role, location, job ID, requirements, or author remains a new post. Different
LinkedIn activity IDs also remain distinct even when their text is identical.
When author identity is unavailable, the collector keeps the post rather than
risk a false duplicate.

---

## 📊 Output Data Schema

Exported files are located in `output/runs/<date_time>/`:

- `qualified_leads_24h.json` and `.csv`
- `qualified_leads_7d.json` and `.csv`
- `rejected_posts_24h.json` and `.csv`
- `rejected_posts_7d.json` and `.csv`
- `mail_queue_24h.json`, `.jsonl`, and `.csv`
- `mail_queue_7d.json`, `.jsonl`, and `.csv`
- `run_summary.json`
- `checkpoints/` and `diagnostics/`

### CSV Columns for Automation Tools:
| Column | Description |
|---|---|
| `recruiter_email` | Primary clean recruiter email address |
| `recruiter_name` | Recruiter's full name (or fallback) |
| `job_role` | Classformed role (e.g., `AI Engineer`, `Python Developer`) |
| `post_url` | Optional direct LinkedIn post URL when passively available |
| `trust_score` | Lead quality score (0–100) |
| `is_corporate_email` | `True` if company domain, `False` if free webmail (@gmail) |
| `review_needed` | `True` if free webmail or trust score < 60 |
| `in_cooldown` | `True` if recruiter was collected within the last 7 days |
| `post_age_days` | Age of post in days (e.g. `2.5`, `-1` for unknown) |
| `source` | Collection source, normally `playwright_local` |
| `post_snippet` | First 300 characters of post text |

---

## 🛡️ Lead Trust Score System

- **Base Score:** 70
- **+25 pts:** Verified corporate domain (`@company.com`, `@razorpay.com`)
- **+15 pts:** Direct application instruction (`"send resume to"`, `"mail CV"`)
- **-15 pts:** Free webmail domain (`@gmail.com`, `@yahoo.com`)
- **-35 pts:** Comment farming bait (`"drop email below"`, `"comment interested"`)
- **-40 pts:** Fee / course promotion (`"placement fee"`, `"masterclass"`, `"enroll now"`)
- **-20 pts:** WhatsApp group links (`"chat.whatsapp.com"`)

Leads with a Trust Score **< 40** are automatically discarded.

---

## 📁 Project Directory Map

```
d:\New folder\linkedin-hiring-collector\
├── docs\                              # Technical specifications & architecture guides
├── collectors\                        # LinkedIn collection implementations
├── processors\                        # Email regex, age parser, geo-filter, trust engine
├── storage\                           # Persistent seen-post and lead history
├── output\                            # Checkpoints, reports, leads, and mail queues
├── logs\                              # Execution log file
├── config.py                          # Unified configuration
├── main.py                            # CLI orchestrator
├── roles.txt                          # Editable/commentable LinkedIn searches
├── requirements.txt                   # Dependencies
└── README.md                          # Quick setup guide
```
