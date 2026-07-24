# Detailed Engineering Implementation Plan (v1.1)

This document serves as the master blueprint and step-by-step implementation roadmap for building the **LinkedIn Hiring Post Collector** in `D:\New folder\linkedin-hiring-collector\`.

---

## 1. Project Directory Structure

```
D:\New folder\linkedin-hiring-collector\
├── docs\
│   ├── PROJECT_SCOPE.md               # Scope & requirements (v1.1)
│   ├── API_SPECIFICATION.md           # API contracts & schemas (v1.1)
│   ├── IN_DEPTH_ANALYSIS.md           # Technical research & heuristics (v1.1)
│   └── IMPLEMENTATION_PLAN_DETAILED.md# This engineering roadmap (v1.1)
├── config.py                          # Unified configuration, credentials, search matrices
├── collectors\
│   ├── __init__.py
│   ├── base_collector.py              # Base abstract class BaseCollector
│   ├── spider_collector.py            # Tier 1: linkedin-spider search_posts() implementation
│   ├── brightdata_collector.py        # Tier 2: Bright Data Web Scraper & SERP implementation
│   └── ddg_collector.py               # Tier 3: DuckDuckGo dorking implementation
├── processors\
│   ├── __init__.py
│   ├── email_extractor.py             # Email regex & obfuscation decoder
│   ├── filters.py                     # Post age (4-day max), India geo-filter, role matcher
│   └── trust_engine.py                # Lead quality & scam detection trust scorer
├── storage\
│   ├── __init__.py
│   └── database.py                    # SQLite engine (dual dedup, cooldown, run logs, exports)
├── output\                            # Auto-generated directory for export files
│   ├── qualified_leads.json
│   └── qualified_leads.csv
├── logs\                              # Auto-generated directory for execution logs
│   └── collector.log
├── main.py                            # CLI orchestrator & summary statistics viewer
├── requirements.txt                   # Dependency manifest
└── README.md                          # Comprehensive setup & operational guide
```

---

## 2. Detailed Module Blueprint & Class Designs

### 2.1 `config.py`
Central configuration module:
- `LI_AT_COOKIE`: String placeholder for burner LinkedIn session cookie
- `BRIGHTDATA_API_KEY`: String placeholder for Bright Data API Key
- `MAX_POST_AGE_DAYS`: `4.0`
- `GLOBAL_EMAIL_COOLDOWN_DAYS`: `14`
- `SEARCH_QUERIES`: List of boolean search query strings
- `TARGET_ROLES`: List of target job role strings
- `INDIA_LOCATIONS`: Extended list of 40+ Indian cities, tech hubs, states, and remote terms
- `EXCLUDED_EMAIL_DOMAINS`: List of system/placeholder domains
- `TRUST_SCORE_MINIMUM`: `40` (Leads below 40 rejected as scam/course promo)

### 2.2 `storage/database.py` (`LeadsDatabase`)
Database manager using Python's `sqlite3`:
- Tables:
  ```sql
  CREATE TABLE IF NOT EXISTS leads (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      recruiter_email TEXT NOT NULL,
      all_emails TEXT,
      recruiter_name TEXT,
      job_role TEXT,
      post_url TEXT NOT NULL,
      post_snippet TEXT,
      is_india BOOLEAN DEFAULT 1,
      post_age_days REAL DEFAULT -1.0,
      is_corporate_email BOOLEAN DEFAULT 0,
      trust_score INTEGER DEFAULT 70,
      review_needed BOOLEAN DEFAULT 0,
      in_cooldown BOOLEAN DEFAULT 0,
      scam_flags TEXT,
      source TEXT,
      collected_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
      UNIQUE(recruiter_email, post_url)
  );

  CREATE TABLE IF NOT EXISTS collection_runs (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      run_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
      total_posts_scanned INTEGER DEFAULT 0,
      qualified_leads_found INTEGER DEFAULT 0,
      duplicates_skipped INTEGER DEFAULT 0,
      cooldown_skipped INTEGER DEFAULT 0,
      errors INTEGER DEFAULT 0,
      sources_used TEXT
  );
  ```
- Methods:
  - `is_post_duplicate(email, post_url)`
  - `is_email_in_cooldown(email, cooldown_days=14)`
  - `save_lead(lead_dict)`
  - `export_to_json(file_path)`
  - `export_to_csv(file_path)`
  - `log_run(stats_dict)`

### 2.3 `processors/trust_engine.py`
Evaluates lead quality score:
- Function: `evaluate_lead_trust(text: str, email: str, is_corporate: bool) -> tuple[int, bool, list[str]]`
- Evaluates corporate vs. free domain, direct application phrasing, comment bait, course/fee keywords, and WhatsApp group links.

### 2.4 `processors/email_extractor.py`
Email extraction & obfuscation handling:
- Pre-cleaning: Decodes `[at]`, `(at)`, `[dot]`, `(dot)`.
- Extraction: `r'\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,7}\b'`
- Filters out system emails, image extensions, placeholder strings.

### 2.5 `processors/filters.py`
Filtering suite:
- `parse_and_filter_post_age(posted_date: str, max_days: float = 4.0)`
- `check_india_location(text: str, author_location: str, keywords: list[str])`
- `match_job_role(text: str, target_roles: list[str])`

### 2.6 `collectors/`
Abstract base + 3 implementations:
- `base_collector.py`: Enforces `collect(queries: list[str]) -> list[RawPost]`
- `spider_collector.py`: Tier 1 `linkedin-spider` keyword search
- `brightdata_collector.py`: Tier 2 Bright Data (Mode A Enrichment + Mode B SERP Search)
- `ddg_collector.py`: Tier 3 `duckduckgo-search` dork collector

### 2.7 `main.py`
Orchestrator CLI:
- Configures dual logging (file `logs/collector.log` + console).
- Executes active collectors.
- Passes raw posts through extraction, filtering, and trust scoring.
- Saves leads to SQLite database (applying dual-level dedup).
- Triggers exports to `output/qualified_leads.json` and `output/qualified_leads.csv`.
- Prints execution summary metrics.

---

## 3. Implementation Step Roadmap

- [x] **Step 1: Architecture Review & Specifications (Complete)**
- [ ] **Step 2: Configuration & Database Layer**
  - Create `requirements.txt`
  - Create `config.py`
  - Create `storage/__init__.py` and `storage/database.py`
- [ ] **Step 3: Processing & Quality Engines**
  - Create `processors/__init__.py`
  - Create `processors/email_extractor.py`
  - Create `processors/filters.py`
  - Create `processors/trust_engine.py`
- [ ] **Step 4: Collection Tier Modules**
  - Create `collectors/__init__.py`
  - Create `collectors/base_collector.py`
  - Create `collectors/ddg_collector.py`
  - Create `collectors/spider_collector.py`
  - Create `collectors/brightdata_collector.py`
- [ ] **Step 5: CLI Orchestrator & Execution**
  - Create `main.py`
  - Create `README.md`
- [ ] **Step 6: End-to-End Verification & Testing**
