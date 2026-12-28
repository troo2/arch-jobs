"""Reads public pages, feeds and APIs. Nothing here logs in anywhere."""
import json
import re
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urljoin, urlsplit

import requests
from bs4 import BeautifulSoup

HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36",
           "Accept-Language": "en-US,en;q=0.9"}
LINKEDIN = "https://www.linkedin.com/jobs-guest/jobs/api/"
FREELANCER = "https://www.freelancer.com/api/projects/0.1/projects/active/"


class SourceError(Exception):
    """A source could not be read; the message is safe to show the user."""


def fetch(url, params=None):
    try:
        r = requests.get(url, params=params, headers=HEADERS, timeout=30)
    except requests.RequestException as e:
        raise SourceError(f"تعذر الاتصال ({type(e).__name__})") from e
    if r.status_code != 200:
        raise SourceError(f"الموقع رد بكود {r.status_code}")
    return r.text


def soup(html):
    return BeautifulSoup(html, "html.parser")


def text_of(node):
    return node.get_text(" ", strip=True) if node else ""


def parse_date(value):
    d = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def is_recent(date, hours):
    return date >= datetime.now(timezone.utc) - timedelta(hours=hours)


# ---- Telegram channels

def clean_channel(name):
    m = re.fullmatch(r"(?:(?:https?://)?t\.me/(?:s/)?|@)?([A-Za-z][A-Za-z0-9_]{3,31})(?:/\d*)?/?", name.strip())
    return m.group(1) if m else None


def parse_channel(html):
    page = soup(html)
    if not page.select_one(".tgme_channel_info, .tgme_channel_history"):
        raise SourceError("القناة غير موجودة أو خاصة أو جروب")
    posts = []
    for m in page.select(".tgme_widget_message[data-post]"):
        when, body = m.select_one("time[datetime]"), m.select(".tgme_widget_message_text")
        if not when:
            continue
        for br in m.select("br"):
            br.replace_with("\n")
        posts.append({"num": int(m["data-post"].split("/")[-1]), "date": parse_date(when["datetime"]),
                      "url": "https://t.me/" + m["data-post"],
                      "text": "\n".join(filter(None, [body[-1].get_text().strip() if body else "", preview_text(m)])),
                      "link": (m.select_one("a.tgme_widget_message_link_preview") or {}).get("href", "")})
    return posts


def preview_text(message):
    """The text Telegram shows for a shared link, such as a LinkedIn post."""
    link = message.select_one("a.tgme_widget_message_link_preview")
    if not link:
        return ""
    title, body = (link.select_one(f".link_preview_{part}") for part in ("title", "description"))
    social = re.search(r"linkedin|lnkd\.in|facebook|instagram|threads|//(?:www\.)?x\.com|twitter", link.get("href", ""))
    # On social networks the title is the author's name, not the job.
    return "\n".join(n.get_text().strip() for n in ((body,) if social else (title, body)) if n)


def telegram_posts(channel, last_seen, max_age_hours, max_pages=20):
    """Posts newer than `last_seen` and within the age limit, oldest first."""
    found, before = {}, None
    for _ in range(max_pages):
        page = parse_channel(fetch(f"https://t.me/s/{channel}", {"before": before} if before else None))
        if not page:
            break
        for p in page:
            if p["num"] > last_seen and is_recent(p["date"], max_age_hours):
                found[p["num"]] = p
        first = min(page, key=lambda p: p["num"])
        if first["num"] <= last_seen or not is_recent(first["date"], max_age_hours) or first["num"] == before:
            break
        before = first["num"]
        time.sleep(1)
    return [found[n] for n in sorted(found)]


# ---- Freelance sites

def listing(html, row, link, base, body=None):
    rows = soup(html).select(row)
    if not rows:
        raise SourceError("شكل الصفحة اتغير ومحتاج تحديث في الكود")
    out = []
    for r in rows:
        a, when = r.select_one(link), r.select_one("time[datetime]")
        if a and when:
            url = urljoin(base, a["href"])
            out.append({"id": re.search(r"/(\d+)", url).group(1), "title": text_of(a), "date": parse_date(when["datetime"]),
                        "text": text_of(r.select_one(body)) if body else "",
                        "url": re.sub(r"(/\d+)-.*", r"\1", url)})
    return out


def mostaql():
    html = fetch("https://mostaql.com/projects", {"category": "engineering-architecture", "sort": "latest"})
    return listing(html, "tr.project-row", "h2 a[href]", "https://mostaql.com", ".project__brief")


def khamsat():
    return listing(fetch("https://khamsat.com/requests"), "li.row-item", "h3 a[href]", "https://khamsat.com")


def freelancer(skill_ids, countries):
    params = {"jobs[]": skill_ids, "countries[]": countries, "limit": 50, "full_description": "true",
              "location_details": "true", "job_details": "true", "compact": "true"}
    out = []
    for p in json.loads(fetch(FREELANCER, params))["result"]["projects"]:
        b, cur = p.get("budget") or {}, (p.get("currency") or {}).get("code", "")
        amount = "-".join(f"{b[k]:g}" for k in ("minimum", "maximum") if b.get(k))
        out.append({"id": str(p["id"]), "title": p["title"], "text": p.get("description") or "",
                    "date": datetime.fromtimestamp(p["time_submitted"], timezone.utc),
                    "url": f"https://www.freelancer.com/projects/{p['seo_url']}",
                    "budget": f"{amount} {cur}" + (" / ساعة" if p.get("type") == "hourly" else "") if amount else ""})
    return out


# ---- LinkedIn

def linkedin_search(search, max_age_hours):
    html = fetch(LINKEDIN + "seeMoreJobPostings/search",
                 {**search, "start": 0, "f_TPR": f"r{int(max_age_hours * 3600)}"})
    jobs = []
    for card in soup(html).select(".base-search-card, .base-card"):
        m = re.search(r"(\d+)$", card.get("data-entity-urn", ""))
        if m:
            jobs.append({"id": m.group(1), "title": text_of(card.select_one(".base-search-card__title")),
                         "company": text_of(card.select_one(".base-search-card__subtitle")),
                         "place": text_of(card.select_one(".job-search-card__location")),
                         "url": f"https://www.linkedin.com/jobs/view/{m.group(1)}"})
    return jobs


def linkedin_details(job_id):
    """(employment type, description)"""
    page = soup(fetch(f"{LINKEDIN}jobPosting/{job_id}"))
    kind = ""
    for item in page.select(".description__job-criteria-item"):
        if "employment type" in text_of(item).lower():
            kind = text_of(item.select_one(".description__job-criteria-text"))
    return kind, text_of(page.select_one(".show-more-less-html__markup"))


# ---- RSS / Atom, such as Google Alerts

def feed_items(url):
    try:
        root = ET.fromstring(fetch(url))
    except ET.ParseError as e:
        raise SourceError("اللينك ده مش RSS") from e
    out = []
    for e in root.iter():
        if e.tag.split("}")[-1] not in ("item", "entry"):
            continue
        v = {c.tag.split("}")[-1]: (c.text or c.get("href") or "").strip() for c in e}
        link = v.get("link", "")
        real = parse_qs(urlsplit(link).query).get("url") if "google.com/url" in link else None
        link = real[0] if real else link
        body = v.get("content") or v.get("description") or v.get("summary") or ""
        if link.startswith("http"):
            out.append({"title": text_of(soup(v.get("title", ""))), "text": text_of(soup(body)), "url": link})
    return out
