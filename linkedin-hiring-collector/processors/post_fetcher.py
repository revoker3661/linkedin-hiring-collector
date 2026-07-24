"""
Public Post Content Fetcher & Metadata Extractor.
Fetches full unabridged post descriptions from public LinkedIn post web pages without login
using HTTP meta tag extraction (<meta name="description">, <meta property="og:description">, JSON-LD),
and extracts exact author name (from URL slug and title) and exact recruiter role.
"""

import re
import time
import json
import html
import requests
import logging
from typing import Dict, Any, Optional
from bs4 import BeautifulSoup

logger = logging.getLogger("LinkedInCollector.PostFetcher")

DEFAULT_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept-Language": "en-US,en;q=0.9",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"
}

def clean_canonical_url(url: str) -> str:
    """Strips query parameters (?rcm=...) and tracking hashes from LinkedIn post URLs."""
    if not url:
        return ""
    clean = url.split("?")[0].split("#")[0].strip()
    return clean

def extract_author_from_url_slug(url: str) -> str:
    """
    Extracts proper title-cased author name from LinkedIn URL slug.
    Example: https://www.linkedin.com/posts/amit-kumar-mishra-a6315842_urgently-hiring... -> "Amit Kumar Mishra"
    """
    clean = clean_canonical_url(url)
    if "/posts/" not in clean and "/in/" not in clean:
        return ""
    try:
        if "/posts/" in clean:
            slug_part = clean.split("/posts/")[1].split("_")[0].split("-activity-")[0].split("-share-")[0]
        else:
            slug_part = clean.split("/in/")[1].split("/")[0]
            
        # Remove trailing ID numbers/hex tokens (e.g. -a6315842, -010331250, -bb3421227)
        parts = slug_part.split("-")
        clean_parts = []
        for p in parts:
            # If part is mostly digits or alphanumeric ID token at the end, stop or skip
            if len(p) >= 6 and (any(c.isdigit() for c in p) and any(c.isalpha() for c in p)):
                continue
            if p.isdigit():
                continue
            if p.lower() in ["posts", "activity", "share", "ugcPost"]:
                continue
            clean_parts.append(p.capitalize())
            
        if len(clean_parts) >= 1:
            return " ".join(clean_parts).strip()
    except Exception as e:
        logger.debug(f"Slug parsing error for {url}: {e}")
    return ""

def infer_recruiter_role(text: str, email: str = "", author_title: str = "") -> str:
    """Infers exact role/title of the person posting (HR, Recruiter, Founder, AI Engineer, etc.)."""
    email_clean = email.lower().strip()
    title_clean = author_title.lower().strip()
    text_clean = text.lower().strip()
    
    # Check email and author title first for explicit HR/Recruiter/Founder status
    if any(email_clean.startswith(prefix) for prefix in ["hr@", "careers@", "jobs@", "talent@", "recruitment@", "hiring@", "resumes@", "apply@"]):
        return "HR / Talent Acquisition"
    if any(k in title_clean for k in ["talent acquisition", "ta specialist", "ta manager", "recruiter", "recruitment", "hr manager", "human resources", "hr executive", "people operations", "staffing"]):
        return "HR / Talent Acquisition"
    if any(k in title_clean for k in ["founder", "co-founder", "ceo", "cto", "managing director", "owner", "proprietor"]):
        return "Founder / Executive Leadership"
    if any(k in title_clean for k in ["engineering manager", "technical lead", "tech lead", "team lead", "vp engineering", "head of engineering", "delivery manager"]):
        return "Engineering Manager / Tech Lead"

    # Next check text signatures/intro lines
    if any(k in text_clean for k in ["talent acquisition", "ta specialist", "ta manager", "technical recruiter", "hr manager", "human resources", "hr executive", "people operations"]):
        return "HR / Talent Acquisition"
    if any(k in text_clean for k in ["founder", "co-founder", "ceo", "managing director"]):
        return "Founder / Executive Leadership"
    if any(k in text_clean for k in ["engineering manager", "technical lead", "tech lead", "vp engineering", "head of engineering"]):
        return "Engineering Manager / Tech Lead"
        
    return "Hiring Contact / Recruiter"

def fetch_public_post_content(post_url: str, timeout: int = 10) -> Optional[Dict[str, str]]:
    """
    Fetches public LinkedIn post page HTML and extracts full unabridged description,
    exact author name, and recruiter role without truncation.
    """
    clean_url = clean_canonical_url(post_url)
    if not clean_url or "linkedin.com" not in clean_url:
        return None

    try:
        response = requests.get(clean_url, headers=DEFAULT_HEADERS, timeout=timeout)
        if response.status_code != 200:
            return None

        html_content = response.text
        soup = BeautifulSoup(html_content, "html.parser")

        # 1. Extract Full Unabridged Post Text
        meta_desc = ""
        og_desc = soup.find("meta", property="og:description")
        if og_desc and og_desc.get("content"):
            meta_desc = html.unescape(og_desc["content"])
        else:
            name_desc = soup.find("meta", attrs={"name": "description"})
            if name_desc and name_desc.get("content"):
                meta_desc = html.unescape(name_desc["content"])

        # Also check JSON-LD articleBody if available
        json_ld_text = ""
        json_author = ""
        json_role = ""
        for script in soup.find_all("script", type="application/ld+json"):
            try:
                data = json.loads(script.string or "{}")
                if isinstance(data, dict):
                    if data.get("articleBody"):
                        json_ld_text = html.unescape(data["articleBody"])
                    author_data = data.get("author", {})
                    if isinstance(author_data, dict):
                        json_author = author_data.get("name", "")
                        json_role = author_data.get("jobTitle", "")
            except Exception:
                pass

        full_post_text = json_ld_text or meta_desc or ""

        # 2. Extract Exact Author Name
        author_name = json_author
        if not author_name or len(author_name) < 2 or any(tag in author_name.lower() for tag in ["#hiring", "python", "developer", "engineer", "urgently"]):
            # Try parsing from og:title or <title>
            og_title = soup.find("meta", property="og:title")
            title_text = html.unescape(og_title["content"]) if og_title and og_title.get("content") else (soup.title.string if soup.title else "")
            
            # Pattern: "Name on LinkedIn: ..." or "Name posted on LinkedIn"
            if "on LinkedIn:" in title_text:
                author_name = title_text.split("on LinkedIn:")[0].strip()
            elif "on LinkedIn" in title_text:
                author_name = title_text.split("on LinkedIn")[0].strip()
            elif "|" in title_text:
                parts = [p.strip() for p in title_text.split("|")]
                for p in parts:
                    if "on LinkedIn" in p:
                        author_name = p.replace("on LinkedIn", "").strip()
                        break

        # If still missing or looks like job keywords, use clean URL slug
        if not author_name or any(w in author_name.lower() for w in ["hiring", "python", "developer", "engineer", "urgently", "looking for"]):
            slug_name = extract_author_from_url_slug(clean_url)
            if slug_name and len(slug_name) > 2:
                author_name = slug_name
            else:
                author_name = author_name or "LinkedIn Recruiter"

        # 3. Infer Recruiter Role
        author_role = json_role or infer_recruiter_role(full_post_text, author_title=author_name)

        return {
            "text": full_post_text,
            "snippet": full_post_text[:300].replace("\n", " "),
            "full_post": full_post_text,
            "author_name": author_name,
            "author_role": author_role,
            "canonical_url": clean_url
        }

    except Exception as e:
        logger.debug(f"Failed to fetch public post content for {clean_url}: {e}")
        return None

