import json
from bs4 import BeautifulSoup
import re
import sys

# bypass unicode error on windows console
sys.stdout.reconfigure(encoding='utf-8')

with open("search_dom_debug.html", "r", encoding="utf-8") as f:
    soup = BeautifulSoup(f.read(), "html.parser")
    
posts = soup.find_all("div", role="listitem")
print(f"Found {len(posts)} posts")

for i, p in enumerate(posts):
    text_box = p.find(attrs={"data-testid": "expandable-text-box"})
    text = text_box.get_text(separator="\n", strip=True) if text_box else ""
    
    author_name = "Unknown"
    # The name is often in a span inside a link to the profile that doesn't have an aria-hidden image
    # Let's just look at the inner text split
    lines = [line.strip() for line in p.get_text(separator="\n").split("\n") if line.strip()]
    if lines:
        if "Feed post" in lines:
            idx = lines.index("Feed post")
            if idx + 1 < len(lines):
                author_name = lines[idx + 1]
    
    print(f"--- POST {i} ---")
    print(f"Author: {author_name}")
    print(f"Lines sample: {lines[:6]}")
