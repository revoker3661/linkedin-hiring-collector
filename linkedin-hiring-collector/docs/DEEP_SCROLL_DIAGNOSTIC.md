# Deep-Scroll Diagnostic Contract

This diagnostic validates one LinkedIn content-search query before the production
collector is changed.

## Exact target

The default query is:

```text
"Hiring" AND "AI Engineer" AND "gmail.com"
```

The target is **200 unique post cards for that one query**.

A post is unique by:

1. its canonical direct LinkedIn post URL, when available; otherwise
2. a SHA-256 fingerprint of its normalized post text, for diagnostic counting.

The text fingerprint proves that scrolling discovered new post content. The
production collector must still distinguish direct post URLs from recruiter
profile URLs.

## Valid stop conditions

The diagnostic may stop only when:

- `target_reached`: 200 unique post cards were captured;
- `feed_exhausted`: the actual scroll root was at its end for eight confirmed
  attempts and no new unique post appeared;
- `max_cycles_reached`: the safety limit was reached;
- authentication, navigation, or browser execution failed.

Every stop condition is written to the JSON report.

## Evidence produced

Each cycle records:

- DOM post-card count;
- newly discovered and total unique posts;
- direct-post URL count;
- selected scroll root;
- scroll position and height before and after;
- pixels moved and remaining bottom gap;
- time spent waiting for real content growth;
- whether an explicit load-more control was clicked;
- end-of-feed confirmation count.

No full post text is written to the diagnostic report. Only hashes, lengths,
direct post URLs, and scroll telemetry are stored.

## Run

From the project directory:

```powershell
python diagnose_scroll.py
```

Useful overrides:

```powershell
python diagnose_scroll.py --target 200 --max-cycles 250 --timeframe past-week
```

This command does not invoke `main.py`, write leads to the database, or modify
the production collector.
