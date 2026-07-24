import time
import os
from pathlib import Path

def setup():
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("Playwright is not installed. Please run: pip install playwright && playwright install chromium")
        return

    profile_dir = Path("storage/chrome_profile").absolute()
    os.makedirs(profile_dir, exist_ok=True)
    
    print(f"\n=======================================================")
    print(f"  🚀 LinkedIn Playwright Local Setup")
    print(f"=======================================================\n")
    print("A Chrome window will now open.")
    print("1. If it asks you to log in, please log in manually.")
    print("2. Solve any CAPTCHAs if they appear.")
    print("3. Check the 'Remember me' box if available.")
    print("4. Close the browser window when you are fully logged in and can see your feed.")
    print("\nPress Enter to open the browser now...")
    input()
    
    with sync_playwright() as p:
        print("Launching browser... (Please interact with the browser window that opens)")
        context = p.chromium.launch_persistent_context(
            user_data_dir=str(profile_dir),
            headless=False,
            args=["--start-maximized"],
            no_viewport=True
        )
        
        page = context.new_page()
        page.goto("https://www.linkedin.com/feed/")
        
        print("\n⏳ Waiting for you to log in and close the browser window...")
        print("The script will automatically continue once you close the Chrome window.")
        
        try:
            # Wait until the user closes the page manually
            page.wait_for_event("close", timeout=0)
        except Exception:
            pass
            
        print("\n✅ Setup complete! Your session is now saved in the local profile.")
        print("You can now run 'python main.py --source local' to start scraping for free.")

if __name__ == "__main__":
    setup()
