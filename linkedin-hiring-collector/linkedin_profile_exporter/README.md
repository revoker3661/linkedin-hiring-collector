# LinkedIn Profile Exporter

This is a separate module for collecting LinkedIn People search profiles into
Excel. It reuses the repository's signed-in Playwright Chrome profile at
`storage/chrome_profile` and the same deep-scroll behavior used by the hiring
collector.

Edit `profile_queries.txt` first. Use one LinkedIn People search per line;
commented lines are ignored.

Run all active searches:

```powershell
.\.venv\Scripts\python.exe linkedin_profile_exporter\collect_profiles.py
```

Run one temporary search without editing the file:

```powershell
.\.venv\Scripts\python.exe linkedin_profile_exporter\collect_profiles.py --query "AI Engineer India"
```

The module scrolls until five stable feed-end checks, a bounded no-growth
fail-safe, or the configured safety limit. It first discovers profile URLs,
then visits each profile and stores visible profile data, including the full
profile text, section JSON, experience, education, skills, contact-info text
when LinkedIn exposes it, and email candidates found in visible text.

Each run is isolated under:

```text
linkedin_profile_exporter/output/runs/YYYY-MM-DD_HH-MM-SS/
```

The folder contains `linkedin_profiles.xlsx`, `profiles.json`, `profiles.csv`,
`profile_run_summary.json`, checkpoints, and workbook verification/preview
files. JSON and CSV are written incrementally so an interrupted run retains
discovered data.

“All data” means all profile fields visible to the authenticated LinkedIn
session. Private, hidden, or permission-gated fields cannot be extracted by a
browser session that cannot see them.

## Chrome extension mode

If you prefer to open the People search or Group members page yourself and click a button, use the
extension in [`chrome_extension`](chrome_extension/README.md). Start the local
bridge first, load that folder as an unpacked Chrome extension, open a LinkedIn
People search or Group members page, and click **Start**. The extension
deep-scrolls the current list, processes each discovered profile in a
background tab, and keeps JSON, CSV, and Excel output synchronized in the run
folder.

The extension stops scrolling before finalizing every profile already
discovered, so clicking Stop preserves the complete member list; rows whose
detail pages were not opened remain marked `queued`.
