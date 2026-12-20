# Chrome extension setup

## 1. Start the local Excel bridge

From the repository root:

```powershell
.\.venv\Scripts\python.exe linkedin_profile_exporter\bridge_server.py
```

Keep this terminal open while the extension is running. It listens only on
`127.0.0.1:8765` and writes run folders under:

```text
linkedin_profile_exporter/output/extension_runs/YYYY-MM-DD_HH-MM-SS/
```

After updating the project files, restart this bridge terminal before starting
a new run so the newest endpoints are loaded.

## 2. Load the extension in Chrome

1. Open `chrome://extensions`.
2. Turn on **Developer mode**.
3. Click **Load unpacked**.
4. Select this `chrome_extension` folder.

## 3. Run a profile export

1. Open a LinkedIn People search or a LinkedIn Group members page, such as:
   `https://www.linkedin.com/search/results/people/?keywords=AI%20Engineer%20India`
   or `https://www.linkedin.com/groups/59116/members/`.
2. Click the extension icon.
3. Click **Start**.

If the search page was already open before the extension was loaded, the
extension injects its content script automatically when you click **Start**.

The extension scrolls the current People search or Group members list, deduplicates profile URLs,
and processes profiles in a background tab. The popup shows discovered,
processed, queued, and failed counts. Use **Pause**, **Resume**, or **Stop** at
any time. **Stop** stops scrolling first, persists every profile already
discovered, and finalizes immediately; those rows remain marked `queued` if
their detail page was not scraped yet.

The bridge writes every discovered member immediately as a `queued` row in
JSON, CSV, and Excel. Detailed profile scraping updates that same row. It
performs a final workbook export when the search reaches the last candidate or
you click Stop.

The exporter collects information visible to the signed-in account. It cannot
access private or permission-gated fields.

For Group members, LinkedIn must actually expose the member directory to the
signed-in account. If LinkedIn redirects `/groups/<id>/members/` back to the
group home or shows a pending **Withdraw request to join** state, there is no
member list for the extension to collect; join approval is required first.
