# 🎯 LinkedIn Hiring Post Collector (India AI/ML/Python)

An automated Python pipeline that collects recruiter hiring posts from LinkedIn for **Python Developer, AI/ML Engineer, GenAI, and LLM roles in India**, extracts recruiter emails, enforces a **strict 4-day max post age**, runs **dual-level deduplication** (post-level + 14-day email cooldown), evaluates a **Lead Trust Score** to filter out course scams, and exports clean JSON + CSV ready for email automation tools.

---

## 🏗️ Architecture Overview

```
                          ┌───────────────────────────┐
                          │    3 Collection Tiers     │
                          └─────────────┬─────────────┘
                                        │
           ┌────────────────────────────┼────────────────────────────┐
           ▼                            ▼                            ▼
┌─────────────────────┐      ┌────────────────────┐      ┌──────────────────────┐
│  Tier 1: Spider     │      │ Tier 2: BrightData │      │ Tier 3: DuckDuckGo  │
│  search_posts()     │      │ Web Scraper / SERP │      │ Public Dork Index    │
└──────────┬──────────┘      └──────────┬─────────┘      └──────────┬───────────┘
           │                            │                           │
           └────────────────────────────┼───────────────────────────┘
                                        │
                                        ▼
                          ┌───────────────────────────┐
                          │   Processing & Filters    │
                          │ • Email Regex & Decoder   │
                          │ • Age Filter (Max 4 Days) │
                          │ • India Geo-Filter        │
                          │ • Role Keyword Matcher    │
                          │ • Trust Score Evaluator   │
                          └─────────────┬─────────────┘
                                        │
                                        ▼
                          ┌───────────────────────────┐
                          │    SQLite Engine          │
                          │ • Post-level Dedup        │
                          │ • 14-Day Email Cooldown   │
                          │ • Run Logging             │
                          └─────────────┬─────────────┘
                                        │
                                        ▼
                          ┌───────────────────────────┐
                          │     Output Files          │
                          │ • qualified_leads.json    │
                          │ • qualified_leads.csv     │
                          └───────────────────────────┘
```

---

## ⚡ Quick Setup Guide

### 1. Prerequisites
- Python 3.10+ installed
- A secondary / burner LinkedIn account (for Tier 1 `linkedin-spider` searches)

### 2. Installation
Navigate to the project folder and install dependencies:
```bash
cd "d:\New folder\linkedin-hiring-collector"
pip install -r requirements.txt
```

### 3. Configuration

#### Option A: Editing `config.py`
Open `config.py` and replace placeholders with your credentials:
```python
LI_AT_COOKIE = "YOUR_BURNER_ACCOUNT_LI_AT_COOKIE_HERE"
BRIGHTDATA_API_KEY = "YOUR_BRIGHTDATA_API_KEY_HERE"  # Optional
```

#### Option B: Environment Variables
Alternatively, set environment variables in your terminal:
```bash
# PowerShell
$env:LI_AT_COOKIE="your_li_at_cookie_value"
$env:BRIGHTDATA_API_KEY="your_brightdata_api_key"
```

---

## 🔑 How to Get Your `li_at` Cookie (30 Seconds)

1. Open Chrome and log into LinkedIn using your **burner account**.
2. Press `F12` (or Right-Click $\rightarrow$ Inspect) to open Developer Tools.
3. Click on the **Application** tab at the top.
4. Expand **Cookies** in the left sidebar and click `https://www.linkedin.com`.
5. Find the cookie named **`li_at`**.
6. Double-click its **Value**, copy it, and paste it into `config.py`.

---

## 🚀 Running the Collector

### Run All Tiers (Default)
```bash
python main.py
```

### Run Only Specific Tiers
```bash
# Run Tier 1 (linkedin-spider direct search) only
python main.py --source spider

# Run Tier 3 (DuckDuckGo public dorks) only
python main.py --source ddg

# Run Tier 2 (Bright Data SERP API) only
python main.py --source brightdata
```

### Enable Bright Data Enrichment for Truncated Snippets
```bash
python main.py --enrich
```

### Export Existing Database Without Re-Scraping
```bash
python main.py --export-only
```

---

## 📊 Output Data Schema

Exported files are located in `output/`:
- `output/qualified_leads.json`
- `output/qualified_leads.csv`

### CSV Columns for Automation Tools:
| Column | Description |
|---|---|
| `recruiter_email` | Primary clean recruiter email address |
| `recruiter_name` | Recruiter's full name (or fallback) |
| `job_role` | Classformed role (e.g., `AI Engineer`, `Python Developer`) |
| `post_url` | Direct URL to the LinkedIn post |
| `trust_score` | Lead quality score (0–100) |
| `is_corporate_email` | `True` if company domain, `False` if free webmail (@gmail) |
| `review_needed` | `True` if free webmail or trust score < 60 |
| `in_cooldown` | `True` if recruiter was contacted within last 14 days |
| `post_age_days` | Age of post in days (e.g. `2.5`, `-1` for unknown) |
| `source` | Collection source (`linkedin-spider`, `duckduckgo`, `brightdata`) |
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
├── collectors\                        # Tier 1, 2, 3 scrapers
├── processors\                        # Email regex, age parser, geo-filter, trust engine
├── storage\                           # SQLite database & dual deduplication
├── output\                            # qualified_leads.json & qualified_leads.csv
├── logs\                              # Execution log file
├── config.py                          # Unified configuration
├── main.py                            # CLI orchestrator
├── requirements.txt                   # Dependencies
└── README.md                          # Quick setup guide
```
