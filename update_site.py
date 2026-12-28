"""Collects new jobs and merges them into the website's jobs.json.

Usage: python3 update_site.py path/to/jobs.json
"""
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import bot
import filters

KEEP_DAYS = 5
HOURS = 48


class Collector(bot.Bot):
    """The same search as the Telegram bot, but it gathers rows instead of messages."""

    def __init__(self, cfg, store):
        super().__init__("unused", cfg, store)
        self.rows = []

    def queue(self, key, match, source, title, summary, url, *facts, posted=None, origin=None):
        if self.store.seen(key):
            return
        self.store.add_job(key, title, match[1] == "freelance")
        facts = [re.sub(r"^[^\w@]+", "", part).strip() for f in facts if f for part in f.split(" | ")]
        now = datetime.now(timezone.utc)
        self.rows.append({
            "id": re.sub(r"[^A-Za-z0-9]", "-", key.replace("مستقل", "mostaql").replace("خمسات", "khamsat"))[:80],
            "key": key, "work": match[1], "cat": match[0], "title": title, "summary": summary, "url": url,
            "origin": origin or "",
            "source": source, "facts": [f for f in facts if f],
            "region": filters.region(" ".join([title, summary, *facts]), self.cfg) or "",
            "posted": (posted or now).isoformat(timespec="seconds"), "exact": posted is not None})


def update(path):
    old = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"jobs": [], "rejected": []}
    cfg = json.loads((bot.HERE / "config.json").read_text(encoding="utf-8"))
    cfg.update(max_age_hours=HOURS, site_max_age_hours=KEEP_DAYS * 24, linkedin_searches_per_round=4, linkedin_details_per_round=8)
    # Sites that refuse the machine this runs on, so it does not keep asking them.
    for name in filter(None, os.environ.get("SKIP_SOURCES", "").split(",")):
        cfg[name] = False
    store = bot.Store(":memory:")
    store.set("linkedin_turn", old.get("linkedin_turn", 0))
    for j in old["jobs"]:
        store.add_job(j["key"], "", 0)
    for key in old["rejected"]:
        store.reject(key)
    c = Collector(cfg, store)
    _, problems = c.collect()
    now = datetime.now(timezone.utc)
    cutoff = (now - timedelta(days=KEEP_DAYS)).isoformat()
    jobs = sorted((j for j in c.rows + old["jobs"] if j["posted"] >= cutoff), key=lambda j: j["posted"], reverse=True)
    # The same ad is often posted again with small changes; keep the newest.
    unique = {}
    for j in jobs:
        unique.setdefault((filters.normalize(j["title"]), filters.normalize(j["summary"])[:60]), j)
    jobs = list(unique.values())
    rejected = [r[0] for r in store.run("SELECT key FROM jobs WHERE message IS NULL ORDER BY rowid")][-500:]
    data = {"updated": now.isoformat(timespec="seconds"), "problems": problems,
            "linkedin_turn": int(store.get("linkedin_turn") or 0), "rejected": rejected, "jobs": jobs}
    path.write_text(json.dumps(data, ensure_ascii=False, indent=0), encoding="utf-8")
    print("new:", len(c.rows), "| total:", len(jobs), "| problems:", problems or "none")
    for j in c.rows:
        print("-", j["work"], "|", j["title"], "|", j["source"])


if __name__ == "__main__":
    update(Path(sys.argv[1]))
