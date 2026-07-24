"""
Email Extraction & Obfuscation Decoding Engine.
Extracts email addresses from raw post text, decodes common obfuscations ([at], [dot]),
and filters out false positives, system emails, and image filenames.
"""

import re
import logging
from typing import List, Tuple
from config import EXCLUDED_EMAIL_DOMAINS, EXCLUDED_EMAIL_PREFIXES, FREE_WEBMAIL_DOMAINS

logger = logging.getLogger("LinkedInCollector.EmailExtractor")

# Strict email regex
EMAIL_REGEX = r'\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,7}\b'

# Common media asset extensions that break regex
IMAGE_EXTENSIONS = ('.png', '.jpg', '.jpeg', '.gif', '.webp', '.svg', '.js', '.css')

def decode_obfuscated_text(text: str) -> str:
    """Decodes obfuscated email patterns like 'name [at] domain [dot] com'."""
    if not text:
        return ""
    
    # Replace obfuscated @ symbols
    cleaned = re.sub(r'\s*\[\s*at\s*\]\s*|\s*\(\s*at\s*\)\s*|\s+at\s+', '@', text, flags=re.IGNORECASE)
    # Replace obfuscated . symbols (only if adjacent to @ or domain structure)
    cleaned = re.sub(r'\s*\[\s*dot\s*\]\s*|\s*\(\s*dot\s*\)\s*', '.', cleaned, flags=re.IGNORECASE)
    return cleaned

def is_valid_email(email: str) -> bool:
    """Validates whether an extracted email string is a genuine contact email."""
    if not email:
        return False
        
    email_clean = email.lower().strip()

    # Reject media extensions
    if email_clean.endswith(IMAGE_EXTENSIONS):
        return False

    # Check prefix exclusions (e.g. noreply@, info@)
    parts = email_clean.split('@')
    if len(parts) != 2:
        return False
        
    prefix, domain = parts[0], parts[1]

    if prefix in EXCLUDED_EMAIL_PREFIXES:
        return False

    # Check domain exclusions
    if any(domain.endswith(ex_domain) for ex_domain in EXCLUDED_EMAIL_DOMAINS):
        return False

    return True

def extract_and_validate_emails(text: str) -> Tuple[List[str], bool]:
    """
    Extracts all valid contact email addresses from post text.
    Returns (list_of_valid_emails, is_primary_email_corporate).
    """
    if not text:
        return [], False

    decoded_text = decode_obfuscated_text(text)
    raw_matches = re.findall(EMAIL_REGEX, decoded_text)

    valid_emails = []
    seen = set()

    for match in raw_matches:
        email_clean = match.lower().strip()
        if email_clean not in seen and is_valid_email(email_clean):
            seen.add(email_clean)
            valid_emails.append(email_clean)

    if not valid_emails:
        return [], False

    # Check if primary email is corporate domain
    primary_domain = valid_emails[0].split('@')[1]
    is_corporate = not any(primary_domain.endswith(free_domain) for free_domain in FREE_WEBMAIL_DOMAINS)

    return valid_emails, is_corporate
