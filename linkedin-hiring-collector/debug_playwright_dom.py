import time
from pathlib import Path
from urllib.parse import quote

def debug_dom():
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("Playwright not installed.")
        return
        
    profile_dir = Path("storage/chrome_profile").absolute()
    query = "Hiring AI Engineer India email"
    url = f"https://www.linkedin.com/search/results/content/?datePosted=%22past-week%22&keywords={quote(query)}&origin=FACETED_SEARCH&sortBy=%22date_posted%22"
    
    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            user_data_dir=str(profile_dir),
            headless=False,
            args=["--start-maximized"],
            no_viewport=True
        )
        
        page = context.new_page()
        print(f"Going to {url}")
        page.goto(url, wait_until="domcontentloaded")
        time.sleep(5)
        
        # Save HTML
        html = page.content()
        with open("search_dom_debug.html", "w", encoding="utf-8") as f:
            f.write(html)
            
        print("Saved to search_dom_debug.html")
        context.close()

if __name__ == "__main__":
    debug_dom()
