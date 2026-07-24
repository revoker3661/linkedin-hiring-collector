from bs4 import BeautifulSoup

with open("search_dom_debug.html", "r", encoding="utf-8") as f:
    soup = BeautifulSoup(f.read(), "html.parser")
    
posts = soup.find_all("div", role="listitem")
for i, p in enumerate(posts):
    links = [a.get("href") for a in p.find_all("a") if a.get("href")]
    print(f"Post {i} links:")
    for l in links:
        print(f"  - {l}")
