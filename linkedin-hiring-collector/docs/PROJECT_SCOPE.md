# Project Scope — LinkedIn Hiring Post Collector

## 1. Project Overview

**Project Name:** LinkedIn Hiring Post Collector  
**Version:** 1.1 (Enhanced Architecture Review)  
**Author:** AntiGravity AI Pair Engineer  
**Updated:** 2026-07-23  

### 1.1 Problem Statement
Every day, hundreds of recruiters and HR professionals post "We are hiring" messages on LinkedIn for AI/ML, Python, GenAI, and related roles in India. Many of these posts include direct email addresses where candidates can send their resumes. Manually searching for these posts, copying emails, and applying is extremely time-consuming and inefficient.

### 1.2 Solution
An automated Python-based pipeline that:
1. Searches LinkedIn for hiring posts matching specific role keywords across 3 collection tiers
2. Extracts and decodes obfuscated recruiter email addresses from post text
3. Filters for **India-only positions posted within the last 4 days**
4. Executes **dual-level deduplication** (post-level & 14-day email cooldown)
5. Assigns a **Lead Trust/Quality Score** (filtering out course scams & comment bait)
6. Outputs clean, structured data (JSON + CSV) ready for immediate ingestion by email automation tools

---

## 2. Target Users

- Job seekers in AI/ML/Python/GenAI domain looking for roles in India
- Automation engineers using SMTPLib, Instantly, Lemlist, MailMeteor, or n8n for email outreach

---

## 3. Functional Requirements

### 3.1 Data Collection
| ID | Requirement | Priority |
|----|-------------|----------|
| FR-01 | Search LinkedIn posts using boolean keyword queries (e.g., `"Hiring" AND "AI Engineer" AND "gmail.com"`) | **Must Have** |
| FR-02 | Support multiple search queries per run | **Must Have** |
| FR-03 | Support 3 collection sources: `linkedin-spider`, Bright Data (Scraper & SERP APIs), DuckDuckGo | **Must Have** |
| FR-04 | Gracefully degrade if a source is unavailable or unconfigured | **Must Have** |
| FR-05 | Rate-limit all API/scraping calls with randomized jitter | **Must Have** |

### 3.2 Data Processing & Quality Assessment
| ID | Requirement | Priority |
|----|-------------|----------|
| FR-06 | Extract email addresses from post text using robust regex | **Must Have** |
| FR-07 | Handle obfuscated emails (`name [at] domain [dot] com`, `name(at)domain(dot)com`) | **Must Have** |
| FR-08 | Filter out system/placeholder emails (noreply@, support@, example@, image assets) | **Must Have** |
| FR-09 | Filter posts to only those **≤ 4 days old** (supporting ISO, relative string, and unix epoch dates) | **Must Have** |
| FR-10 | Filter posts to India-only (match against 40+ Indian city, tech hub, state & remote keywords) | **Must Have** |
| FR-11 | Match posts against target role keywords | **Must Have** |
| FR-12 | Calculate **Lead Trust Score** & flag scam/course posts ("drop email below", "placement fee") | **Must Have** |
| FR-13 | Differentiate corporate domain emails vs. free webmails (`@gmail.com`, `@yahoo.com`) | **Must Have** |

### 3.3 Deduplication & History Management
| ID | Requirement | Priority |
|----|-------------|----------|
| FR-14 | SQLite database for persistent storage & deduplication | **Must Have** |
| FR-15 | Composite Post Deduplication: `UNIQUE(recruiter_email, post_url)` | **Must Have** |
| FR-16 | Global Email Cooldown: Track when an email was last contacted (14-day window) | **Must Have** |
| FR-17 | Track collection run metrics (total scanned, qualified found, duplicates skipped, errors) | **Must Have** |

### 3.4 Output & Automation Readiness
| ID | Requirement | Priority |
|----|-------------|----------|
| FR-18 | Export qualified leads to `output/qualified_leads.json` | **Must Have** |
| FR-19 | Export qualified leads to `output/qualified_leads.csv` with customizable outreach headers | **Must Have** |
| FR-20 | Each lead includes: email, recruiter name, role, post URL, snippet, trust score, corporate flag | **Must Have** |

### 3.5 Logging & Monitoring
| ID | Requirement | Priority |
|----|-------------|----------|
| FR-21 | Log all collection activities to `logs/collector.log` | **Must Have** |
| FR-22 | Log formatted output to console | **Must Have** |
| FR-23 | Detailed per-source statistics logging | **Must Have** |

---

## 4. Architecture Enhancements (V1.1 Review Summary)

Following a comprehensive architectural review, the following key enhancements have been integrated:

1. **Dual-Level Deduplication Engine:**
   - Level 1: `UNIQUE(recruiter_email, post_url)` prevents re-ingesting the exact same post lead.
   - Level 2: `14-day Global Cooldown` flags if `hr@company.com` was already captured in a different post within the last 2 weeks, preventing spamming recruiters.
2. **Bright Data Multi-Mode Integration:**
   - Mode A (Enrichment): Fetches full text for post URLs discovered via search engines.
   - Mode B (SERP Fallback): Uses Bright Data's Web Unlocker / SERP API to execute Google Dorks at scale when local DDG queries hit rate limits.
3. **Scam & Course Filter (Lead Trust Engine):**
   - Automatically penalizes posts containing phrases like *"comment interested"*, *"drop your email"*, *"placement fee"*, *"whatsapp group"*, *"enroll now"*.
   - Boosts posts with direct instructions: *"send CV to"*, *"share resume at"*, *"mail your portfolio"*.
4. **Enhanced India Geo-Dictionary:**
   - Includes state names, specific tech clusters (Whitefield, Cyber City, Electronic City, HITEC City, HSR Layout), and remote variations (`India Remote`, `WFH India`).
5. **Robust Date Normalizer:**
   - Standardizes inputs across `2h ago`, `4d ago`, `2026-07-21T10:00:00Z`, `1721500000`, returning explicit post age in days.

---

## 5. Target Roles & Keyword Matrices

### Role Keywords
```
Python Developer, Python Engineer, AI Engineer, Artificial Intelligence Engineer,
Machine Learning Engineer, ML Engineer, AIML Engineer, GenAI Engineer, Generative AI,
Forward Deployed Engineer, LLM Engineer, Large Language Model, Data Scientist,
Deep Learning Engineer, NLP Engineer, Computer Vision Engineer, AI/ML Specialist
```

### India Geography Keywords (40+ terms)
```
India, Bangalore, Bengaluru, Hyderabad, Pune, Mumbai, Delhi, NCR, Gurgaon, Gurugram,
Noida, Chennai, Kolkata, Ahmedabad, Jaipur, Kochi, Cochin, Coimbatore, Indore, Chandigarh,
Mohali, Trivandrum, Thiruvananthapuram, Mysuru, Surat, Vadodara,
Whitefield, Electronic City, Cyber City, HSR Layout, Gachibowli, HITEC City,
Remote India, Pan India, India Remote, Work from Home India, WFH India
```

---

## 6. Deliverables Directory Map

```
d:\New folder\linkedin-hiring-collector\
├── docs\
│   ├── PROJECT_SCOPE.md               # Scope & functional spec (Updated v1.1)
│   ├── API_SPECIFICATION.md           # API contracts & schema specs (Updated v1.1)
│   ├── IN_DEPTH_ANALYSIS.md           # Technical research & anti-bot design (Updated v1.1)
│   └── IMPLEMENTATION_PLAN_DETAILED.md# Step-by-step code implementation guide (Updated v1.1)
├── config.py                          # Unified configuration & search matrices
├── collectors\
│   ├── __init__.py
│   ├── base_collector.py              # Base abstract collector interface
│   ├── spider_collector.py            # Tier 1: linkedin-spider collector
│   ├── brightdata_collector.py        # Tier 2: Bright Data Web Scraper & SERP collector
│   └── ddg_collector.py               # Tier 3: DuckDuckGo dork collector
├── processors\
│   ├── __init__.py
│   ├── email_extractor.py             # Obfuscation decoder & email extraction
│   ├── filters.py                     # Date (max 4 days), India geo & role filters
│   └── trust_engine.py                # Lead quality & scam detection scorer
├── storage\
│   ├── __init__.py
│   └── database.py                    # SQLite engine (dual dedup & exports)
├── output\                            # Ingestion outputs (.json, .csv)
├── logs\                              # Production execution logs
├── main.py                            # CLI orchestrator & summary viewer
├── requirements.txt                   # Dependency manifest
└── README.md                          # Comprehensive setup & operational guide
```
