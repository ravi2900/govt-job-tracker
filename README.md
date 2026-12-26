# Govt Job Tracker — India

A single-page tracker for open Indian government recruitment, with filters for degree,
experience and location, and your own saved / applied / interview marks.

- **App:** https://ravi2900.github.io/govt-job-tracker/
- **Data:** [`jobs.json`](jobs.json) — rebuilt by the workflow, read by the page on load

- **Standalone copy:** [`standalone.html`](standalone.html) — the single-file rebuild made on 26 Dec 2026. It carries its own embedded data and does not read `jobs.json`; use it when you want one file to send or open offline.
- **Refresh:** `.github/workflows/refresh.yml` runs `refresh.py` every 15 minutes and commits
  `jobs.json` only when something changed. GitHub Pages serves the new file automatically.

## What the automation does and does not do

`refresh.py` visits a list of official board pages (`SOURCES` in the script), pulls out
notification rows with a date and a link, and appends anything it has not seen before as an
**auto-detected** row. Those rows are labelled in the app and carry the source URL, because
the scraper reads a listing page — not the 40-page notification PDF behind it.

It never deletes the curated rows, and it never overwrites their qualification, experience or
vacancy counts. Curated rows are the ones researched by hand; auto rows are a supplement.

**No tracker sees every notification.** Boards publish on their own sites, some only as a PDF
on a district page. The watched list is deliberately official `.gov.in` / `.nic.in` boards:
they are the primary source and polling them politely is fine. Third-party aggregator sites
are not scraped — their terms usually forbid it, and they are downstream of these same boards.

## Adding a board

Add one line to `SOURCES` in `refresh.py`:

```python
("Name shown in the app", "https://board.gov.in/notifications/", "table", "State govt"),
```

`"table"` for pages that list notices in an HTML table, `"links"` for pages that list them as
anchor tags. Then run it locally to see what it picks up before committing:

```bash
python refresh.py jobs.json
```

## Reading the dates

The scraper takes the **earliest date in the row that is still ahead of today** as the closing
date, skips rows where every date is in the past, and skips dates more than 400 days out (that
is usually an archive "available upto" column). It is a heuristic: always confirm the last date
in the official notice before paying a fee.

## Running it locally

```bash
python3 refresh.py jobs.json     # update the data
python3 -m http.server 8000      # then open http://localhost:8000
```

Opening `index.html` directly from disk also works — it falls back to the snapshot embedded in
the file, and your tracker marks are kept in the browser either way.
