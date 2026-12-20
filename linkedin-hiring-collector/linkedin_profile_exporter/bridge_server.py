"""Local bridge for the Chrome extension.

The extension sends one visible profile at a time to this localhost server.
The bridge writes JSON/CSV immediately and synchronizes an XLSX workbook using
the repository's Artifact Tool exporter.
"""

from __future__ import annotations

import argparse
import csv
import json
import logging
import os
import re
import subprocess
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
MODULE_DIR = Path(__file__).resolve().parent
DEFAULT_OUTPUT_ROOT = MODULE_DIR / "output" / "extension_runs"
LOGGER = logging.getLogger("LinkedInProfileBridge")
EXPORT_LOCK = Lock()
RUNS: dict[str, dict] = {}
RUN_ID_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}_[0-9]{2}-[0-9]{2}-[0-9]{2}(?:_[0-9]{2})?$")


def atomic_write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(content, encoding="utf-8")
    for attempt in range(1, 9):
        try:
            temporary.replace(path)
            return
        except PermissionError:
            if attempt == 8:
                raise
            time.sleep(0.1 * attempt)


def atomic_json(path: Path, payload) -> None:
    atomic_write(path, json.dumps(payload, indent=2, ensure_ascii=False))


def write_csv(path: Path, rows: list[dict]) -> None:
    fields = [
        "profile_url", "name", "intro_text", "profile_text",
        "profile_sections_json", "contact_info", "email_candidates",
        "scrape_status", "scrape_error", "search_query", "collected_at",
    ]
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            output = dict(row)
            if isinstance(output.get("email_candidates"), list):
                output["email_candidates"] = "; ".join(output["email_candidates"])
            writer.writerow(output)
    for attempt in range(1, 9):
        try:
            temporary.replace(path)
            return
        except PermissionError:
            if attempt == 8:
                raise
            time.sleep(0.1 * attempt)


def find_node() -> str:
    candidates = [
        "node",
        r"C:\Users\yadav\.cache\codex-runtimes\codex-primary-runtime\dependencies\node\bin\node.exe",
    ]
    for candidate in candidates:
        try:
            if subprocess.run([candidate, "--version"], capture_output=True, check=False).returncode == 0:
                return candidate
        except OSError:
            continue
    raise FileNotFoundError("Node.js was not found for Excel synchronization")


def sync_excel(run: dict, final: bool = False) -> None:
    with EXPORT_LOCK:
        env = os.environ.copy()
        if not final:
            env["PROFILE_EXPORT_PREVIEW"] = "0"
            env["PROFILE_EXPORT_VERIFY"] = "0"
        command = [
            find_node(),
            str(MODULE_DIR / "export_xlsx.mjs"),
            str(run["profiles_json"]),
            str(run["xlsx_path"]),
            str(run["summary_json"]),
        ]
        subprocess.run(command, cwd=str(MODULE_DIR), check=True, env=env)


def update_files(run: dict) -> None:
    atomic_json(run["profiles_json"], run["profiles"])
    write_csv(run["profiles_csv"], run["profiles"])
    atomic_json(run["summary_json"], run["summary"])


def load_run_from_disk(run_id: str) -> dict | None:
    """Rehydrate an unfinished run after the bridge process is restarted."""
    if not RUN_ID_RE.fullmatch(run_id):
        return None
    output_root = DEFAULT_OUTPUT_ROOT.resolve()
    run_dir = (DEFAULT_OUTPUT_ROOT / run_id).resolve()
    if output_root not in run_dir.parents or not run_dir.is_dir():
        return None
    profiles_json = run_dir / "profiles.json"
    summary_json = run_dir / "profile_run_summary.json"
    if not profiles_json.exists() or not summary_json.exists():
        return None
    try:
        profiles = json.loads(profiles_json.read_text(encoding="utf-8"))
        summary = json.loads(summary_json.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(profiles, list) or not isinstance(summary, dict):
        return None
    profile_index = {
        row.get("profile_url"): index
        for index, row in enumerate(profiles)
        if isinstance(row, dict) and row.get("profile_url")
    }
    run = {
        "run_id": run_id,
        "run_dir": run_dir,
        "profiles": profiles,
        "seen": set(profile_index),
        "profile_index": profile_index,
        "summary": summary,
        "profiles_json": profiles_json,
        "profiles_csv": run_dir / "profiles.csv",
        "summary_json": summary_json,
        "xlsx_path": run_dir / "linkedin_profiles.xlsx",
    }
    RUNS[run_id] = run
    return run


def get_run(run_id: str) -> dict | None:
    return RUNS.get(run_id) or load_run_from_disk(run_id)


def _merge_profile(existing: dict, incoming: dict) -> dict:
    """Merge a discovery seed/detail scrape without losing earlier fields."""
    for key, value in incoming.items():
        if key == "email_candidates":
            old = existing.get(key) if isinstance(existing.get(key), list) else []
            new = value if isinstance(value, list) else []
            existing[key] = sorted({str(item).strip().lower() for item in [*old, *new] if str(item).strip()})
            continue
        if value not in (None, "", [], {}):
            existing[key] = value
    old_status = existing.get("scrape_status", "")
    new_status = incoming.get("scrape_status", "")
    if old_status in ("ok", "error") and new_status == "queued":
        existing["scrape_status"] = old_status
    return existing


def _upsert_profiles(run: dict, profiles: list[dict]) -> int:
    changed = 0
    for incoming in profiles:
        profile = dict(incoming or {})
        url = str(profile.get("profile_url", "")).strip()
        if not url:
            continue
        profile.setdefault("scrape_status", "queued")
        index = run["profile_index"].get(url)
        if index is None:
            run["profile_index"][url] = len(run["profiles"])
            run["seen"].add(url)
            run["profiles"].append(profile)
        else:
            _merge_profile(run["profiles"][index], profile)
        changed += 1
    run["summary"]["profiles_discovered"] = len(run["profiles"])
    run["summary"]["profiles_scraped"] = sum(1 for row in run["profiles"] if row.get("scrape_status") == "ok")
    run["summary"]["profiles_ok"] = run["summary"]["profiles_scraped"]
    run["summary"]["profiles_failed"] = sum(1 for row in run["profiles"] if row.get("scrape_status") == "error")
    run["summary"]["last_update"] = datetime.now().isoformat(timespec="seconds")
    return changed


def start_session(payload: dict) -> dict:
    timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    run_dir = DEFAULT_OUTPUT_ROOT / timestamp
    suffix = 2
    while run_dir.exists():
        run_dir = DEFAULT_OUTPUT_ROOT / f"{timestamp}_{suffix:02d}"
        suffix += 1
    run_dir.mkdir(parents=True)
    run_id = run_dir.name
    summary = {
        "run_id": run_id,
        "status": "running",
        "started_at": payload.get("started_at") or datetime.now().isoformat(timespec="seconds"),
        "finished_at": None,
        "source": "chrome_extension",
        "search_url": payload.get("search_url", ""),
        "profiles_discovered": 0,
        "profiles_scraped": 0,
        "profiles_ok": 0,
        "profiles_failed": 0,
        "last_update": datetime.now().isoformat(timespec="seconds"),
    }
    run = {
        "run_id": run_id,
        "run_dir": run_dir,
        "profiles": [],
        "seen": set(),
        "profile_index": {},
        "summary": summary,
        "profiles_json": run_dir / "profiles.json",
        "profiles_csv": run_dir / "profiles.csv",
        "summary_json": run_dir / "profile_run_summary.json",
        "xlsx_path": run_dir / "linkedin_profiles.xlsx",
    }
    RUNS[run_id] = run
    update_files(run)
    return {"run_id": run_id, "run_directory": str(run_dir)}


def record_profile(payload: dict) -> dict:
    run = get_run(payload.get("run_id", ""))
    if run is None:
        raise ValueError("Unknown run_id")
    profile = payload.get("profile") or {}
    url = profile.get("profile_url", "").strip()
    if not url:
        raise ValueError("Profile URL is required")
    _upsert_profiles(run, [profile])
    update_files(run)
    sync_excel(run, final=False)
    return {"accepted": True, "profiles": len(run["profiles"]), "xlsx": str(run["xlsx_path"])}


def record_discovered(payload: dict) -> dict:
    run = get_run(payload.get("run_id", ""))
    if run is None:
        raise ValueError("Unknown run_id")
    profiles = payload.get("profiles") or []
    normalized = []
    for profile in profiles:
        item = dict(profile or {})
        item.setdefault("scrape_status", "queued")
        normalized.append(item)
    _upsert_profiles(run, normalized)
    update_files(run)
    sync_excel(run, final=False)
    return {"accepted": len(normalized), "profiles": len(run["profiles"]), "xlsx": str(run["xlsx_path"])}


def finish_session(payload: dict) -> dict:
    run = get_run(payload.get("run_id", ""))
    if run is None:
        raise ValueError("Unknown run_id")
    run["summary"]["profiles_discovered"] = len(run["profiles"])
    run["summary"]["profiles_scraped"] = sum(1 for row in run["profiles"] if row.get("scrape_status") == "ok")
    run["summary"]["profiles_ok"] = run["summary"]["profiles_scraped"]
    run["summary"]["profiles_failed"] = sum(1 for row in run["profiles"] if row.get("scrape_status") == "error")
    run["summary"]["status"] = payload.get("status", "completed")
    run["summary"]["finished_at"] = payload.get("finished_at") or datetime.now().isoformat(timespec="seconds")
    run["summary"]["last_update"] = run["summary"]["finished_at"]
    update_files(run)
    sync_excel(run, final=True)
    return {"status": run["summary"]["status"], "xlsx": str(run["xlsx_path"]), "profiles": len(run["profiles"])}


class BridgeHandler(BaseHTTPRequestHandler):
    def _respond(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):  # noqa: N802
        self._respond(204, {})

    def do_GET(self):  # noqa: N802
        if urlparse(self.path).path == "/health":
            self._respond(200, {"ok": True, "bridge_version": 2, "active_runs": len(RUNS), "discovery_endpoint": True})
        else:
            self._respond(404, {"error": "Not found"})

    def do_POST(self):  # noqa: N802
        try:
            length = int(self.headers.get("Content-Length", "0"))
            payload = json.loads(self.rfile.read(length) or b"{}")
            path = urlparse(self.path).path
            if path == "/session/start":
                result = start_session(payload)
            elif path == "/discovered":
                result = record_discovered(payload)
            elif path == "/profile":
                result = record_profile(payload)
            elif path == "/session/finish":
                result = finish_session(payload)
            else:
                self._respond(404, {"error": "Not found"})
                return
            self._respond(200, result)
        except Exception as exc:
            LOGGER.exception("Bridge request failed")
            self._respond(500, {"error": f"{type(exc).__name__}: {exc}"})

    def log_message(self, format, *args):  # noqa: A002
        LOGGER.info(format, *args)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the local LinkedIn profile Excel bridge")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    DEFAULT_OUTPUT_ROOT.mkdir(parents=True, exist_ok=True)
    for summary_path in DEFAULT_OUTPUT_ROOT.glob("*/profile_run_summary.json"):
        try:
            summary = json.loads(summary_path.read_text(encoding="utf-8"))
            if summary.get("status") == "running":
                load_run_from_disk(summary_path.parent.name)
        except (OSError, json.JSONDecodeError):
            LOGGER.warning("Could not rehydrate run from %s", summary_path)
    server = ThreadingHTTPServer((args.host, args.port), BridgeHandler)
    LOGGER.info("Profile bridge listening at http://%s:%d", args.host, args.port)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        LOGGER.info("Bridge stopped")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
