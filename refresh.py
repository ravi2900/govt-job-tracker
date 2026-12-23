#!/usr/bin/env python3
"""
refresh.py - keeps jobs.json current for the govt job tracker.

What it does
------------
1. Reads the curated rows already in jobs.json (never deletes them).
2. Visits the watched official listing pages and pulls out notification rows
   (title, date, link) with a small generic parser.
3. Adds anything it has not seen before as an "auto-detected" row, clearly
   labelled, with the source URL so it can be checked.
4. Rewrites jobs.json with meta.snapshot = today and meta.lastRun = now.

What it does NOT do
-------------------
It does not guess last dates it could not read, and it does not touch the
qualification/experience of curated rows. Auto-detected rows are flagged in
their notes so nobody mistakes them for verified data.

Only official *.gov.in / *.nic.in boards are watched: they are the primary
source, they allow polite polling, and they cannot be blocked by a third
party's terms of service.
"""

import hashlib
import json
import re
import sys
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta, timezone

UA = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
                  "Chrome/122.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-IN,en;q=0.9",
}
TIMEOUT = 30

# name, url, parser, sector
SOURCES = [
    ("UPSC - recruitment advertisements", "https://www.upsc.gov.in/advertisements/", "table", "Central govt"),
    ("UPSC - examination notifications", "https://www.upsc.gov.in/exam-notification/", "table", "Central govt"),
    ("BARC - careers", "https://www.barc.gov.in/careers/recruitment.html", "table", "Central research"),
    ("ISRO - current opportunities", "https://www.isro.gov.in/ISRO_EN/CurrentOpportunities.html", "links", "Central research"),
    ("Kerala PSC", "https://www.keralapsc.gov.in/", "links", "State govt"),
    ("RRB - railway recruitment boards", "https://rrb.indianrailways.gov.in/", "links", "Central govt"),
    ("DRDO - vacancies", "https://drdo.gov.in/drdo/offerings/vacancies", "links", "Central research"),
]

DATE_RE = re.compile(r"\b(\d{1,2})[./-](\d{1,2})[./-](\d{4})\b")
MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}
TEXT_DATE_RE = re.compile(r"\b(\d{1,2})\s+(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+(\d{4})\b", re.I)

KEYWORDS = ("recruitment", "notification", "apply online", "vacancy", "vacancies", "advertisement",
            "online form", "engagement", "post of", "examination", "advt")

# titles that are page furniture, not a notification
JUNK = ("welcome", "know more", "click here", "website", "home page", "read more", "view all",
        "download", "instructions", "faq", "contact", "login", "register", "sitemap", "tender",
        "visibility", "view (", " kb)", "open_in_new")
HEADERISH = re.compile(r"^(advertisement\s*(no|number)?\.?|title|name of|sl\.?\s*no|s\.?\s*no|"
                       r"post name|description|date|last date|details)\b", re.I)
# a link worth following looks like a notice, not a nav item
NOTICE_HREF = re.compile(r"(\.pdf|notif|advert|recruit|apply|vacan|career|opportunit|exam)", re.I)


def fetch(url):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        return r.read().decode("utf-8", "ignore")


def text_of(html):
    html = re.sub(r"<script.*?</script>", " ", html, flags=re.S | re.I)
    html = re.sub(r"<style.*?</style>", " ", html, flags=re.S | re.I)
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html)).strip()


def iso_from(m):
    if not m:
        return ""
    try:
        d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        return date(y, mo, d).isoformat()
    except ValueError:
        return ""


def iso_from_text(m):
    if not m:
        return ""
    try:
        return date(int(m.group(3)), MONTHS[m.group(2).lower()[:3]], int(m.group(1))).isoformat()
    except (ValueError, KeyError):
        return ""


def absolute(href, base):
    if not href:
        return ""
    href = href.strip()
    if href.startswith("//"):
        return "https:" + href
    if href.startswith("http"):
        return href
    if href.startswith("/"):
        m = re.match(r"(https?://[^/]+)", base)
        return (m.group(1) if m else base.rstrip("/")) + href
    return base.rstrip("/") + "/" + href


def parse_table(html, base):
    out = []
    for row in re.findall(r"<tr[^>]*>(.*?)</tr>", html, re.S | re.I):
        cells = [text_of(c) for c in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", row, re.S | re.I)]
        cells = [c for c in cells if c]
        if len(cells) < 2:
            continue
        title = max(cells, key=len)
        if len(title) < 18 or HEADERISH.match(title):
            continue
        if any(k in title.lower() for k in JUNK):
            continue
        link = ""
        m = re.search(r'href="([^"]+)"', row, re.I)
        if m:
            link = absolute(m.group(1), base)
        # a row can carry several dates (notification, exam, closing): the closing
        # date is the last one listed, so take the last date-like cell in the row
        found = []
        for c in cells:
            if c == title:
                continue
            d = iso_from(DATE_RE.search(c)) or iso_from_text(TEXT_DATE_RE.search(c))
            if d:
                found.append(d)
        # the closing date is the earliest date in the row that is still ahead of us:
        # notification dates sit in the past, exam dates after the closing date
        future = [d for d in found if d >= date.today().isoformat()]
        last = min(future) if future else ""
        if not last:                      # nothing ahead of today, or no readable date
            continue
        if last > (date.today() + timedelta(days=400)).isoformat():   # archive "available upto" column
            continue
        out.append({"title": title, "last": last, "url": link})
    return out


def parse_links(html, base):
    out = []
    for m in re.finditer(r'<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', html, re.S | re.I):
        href, label = m.group(1), text_of(m.group(2))
        if len(label) < 15 or len(label) > 200:
            continue
        if not any(k in label.lower() for k in KEYWORDS):
            continue
        if any(k in label.lower() for k in JUNK):
            continue
        if not NOTICE_HREF.search(href):
            continue
        if href.lower().startswith(("javascript:", "mailto:", "#")):
            continue
        tail = text_of(html[m.end():m.end() + 400])
        last = iso_from(DATE_RE.search(tail)) or iso_from_text(TEXT_DATE_RE.search(tail)) or ""
        if not last:                      # a link with no nearby date is not a dated notification
            continue
        if last < date.today().isoformat() or last > (date.today() + timedelta(days=400)).isoformat():
            continue
        out.append({"title": label, "last": last, "url": absolute(href, base)})
    return out


STOP = {"and", "the", "for", "of", "to", "in", "on", "at", "by", "with", "post", "posts", "exam",
        "examination", "recruitment", "notification", "advertisement", "advt", "apply", "online",
        "i", "ii", "iii", "2026", "2027", "2028", "india", "indian"}


def tokens(title):
    return {w for w in re.split(r"[^a-z0-9]+", title.lower()) if len(w) > 2 and w not in STOP}


def looks_same(a, b):
    """Two notification titles describe the same thing if their significant words mostly overlap."""
    ta, tb = tokens(a), tokens(b)
    if not ta or not tb:
        return False
    small = min(len(ta), len(tb))
    return len(ta & tb) / small >= 0.75


def guess_sector_quals(title):
    t = title.lower()
    quals = []
    if re.search(r"\b(mbbs|medical|nursing|nurse|pharmac|physician|surgeon)", t):
        quals.append("Medical")
    if re.search(r"\b(engineer|engineering|technical|b\.?tech|scientist)", t):
        quals.append("Engineering")
    if re.search(r"\b(law|legal|judicial|prosecutor)", t):
        quals.append("Law")
    if re.search(r"\b(mba|management|accounts|finance|ca\b)", t):
        quals.append("Management/CA")
    if re.search(r"\b(professor|lecturer|faculty|research)", t):
        quals.append("Post Graduate")
    if re.search(r"\b(10th|matric|multi.?tasking|mts)\b", t):
        quals.append("10th")
    if re.search(r"\b(12th|10\+2|higher secondary|clerk|stenographer)\b", t):
        quals.append("12th")
    return quals or ["Graduate"]


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else "jobs.json"
    with open(path, encoding="utf-8") as f:
        data = json.load(f)

    jobs = data.get("jobs", [])
    today = date.today().isoformat()
    known_urls = {j.get("src", "").rstrip("/") for j in jobs if j.get("src")}
    known = [j.get("title", "") for j in jobs]

    added, errors = [], []
    for name, url, parser, sector in SOURCES:
        try:
            html = fetch(url)
            rows = parse_table(html, url) if parser == "table" else parse_links(html, url)
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError) as e:
            errors.append(f"{name}: {e}")
            continue
        except Exception as e:  # noqa: BLE001 - never let one board break the run
            errors.append(f"{name}: {type(e).__name__}: {e}")
            continue

        for r in rows:
            if r["last"] and r["last"] < today:   # already closed - nothing to apply for
                continue
            if any(looks_same(r["title"], t) for t in known):
                continue
            known.append(r["title"])
            if r["url"]:
                known_urls.add(r["url"].rstrip("/"))
            jid = "auto-" + hashlib.sha1((r["title"] + r["url"]).encode()).hexdigest()[:10]
            jobs.append({
                "id": jid,
                "org": name.split(" - ")[0],
                "title": r["title"][:160],
                "posts": None,
                "quals": guess_sector_quals(r["title"]),
                "exp": "Varies",
                "location": "All India",
                "sector": sector,
                "last": r["last"],
                "site": re.sub(r"^https?://([^/]+).*$", r"\1", url),
                "source": "auto-detected",
                "notes": "Found on the board's listing page on " + today +
                         ("; confirm the last date in the notice." if not r["last"] else "; date read from the listing - confirm in the notice."),
                "restricted": False,
                "src": r["url"] or url,
                "stage": "open",
                "added": today,
                "expected": "",
            })
            added.append(r["title"][:80])

    data["jobs"] = jobs
    data.setdefault("meta", {})
    data["meta"]["snapshot"] = today
    data["meta"]["lastRun"] = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    data["meta"]["autoAdded"] = len(added)
    data["meta"]["errors"] = errors

    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)

    print(f"rows: {len(jobs)} (new this run: {len(added)})")
    for t in added[:20]:
        print("  +", t)
    for e in errors:
        print("  ! ", e)


if __name__ == "__main__":
    main()
