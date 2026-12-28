"""Telegram bot that sends you new architectural-drawing and interior jobs."""
import hashlib
import html
import json
import os
import sqlite3
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

import requests

import filters
import sources

HERE = Path(__file__).resolve().parent
CATEGORY = {"drawings": "📐 رسومات معمارية", "interior": "🛋 انتريور"}
WORK = {"freelance": "🔥 فري لانس", "remote": "🌍 Remote", "onsite": "🏗 On-site"}
HELP = """أنا بتابع شغل الرسومات المعمارية والانتريور وببعتلك الجديد أول بأول.

/check - دوّر دلوقتي
/channels - قنوات التليجرام اللي بتابعها
/add اسم_القناة - ضيف قناة عامة
/remove اسم_القناة - شيل قناة
/feed لينك - ضيف Google Alert أو RSS
/feeds - الـ RSS اللي ضفتها
/removefeed لينك - شيل RSS
/pause - وقف التنبيهات
/resume - رجّع التنبيهات"""


class Store:
    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
            CREATE TABLE IF NOT EXISTS channels(name TEXT PRIMARY KEY COLLATE NOCASE, last_seen INTEGER DEFAULT 0);
            CREATE TABLE IF NOT EXISTS jobs(key TEXT PRIMARY KEY, message TEXT, priority INTEGER, sent INTEGER DEFAULT 0);
            CREATE TABLE IF NOT EXISTS feeds(url TEXT PRIMARY KEY);""")

    def run(self, sql, *args):
        with self.db:
            return self.db.execute(sql, args)

    def get(self, key):
        row = self.run("SELECT value FROM settings WHERE key=?", key).fetchone()
        return row[0] if row else None

    def set(self, key, value):
        self.run("INSERT OR REPLACE INTO settings VALUES(?,?)", key, str(value))

    def channels(self):
        return self.run("SELECT name, last_seen FROM channels ORDER BY name").fetchall()

    def feeds(self):
        return [r[0] for r in self.run("SELECT url FROM feeds ORDER BY rowid")]

    def add_job(self, key, message, priority):
        self.run("INSERT OR IGNORE INTO jobs(key, message, priority) VALUES(?,?,?)", key, message, int(priority))

    def reject(self, key):
        self.run("INSERT OR IGNORE INTO jobs(key, sent) VALUES(?,1)", key)

    def seen(self, key):
        return self.run("SELECT 1 FROM jobs WHERE key=?", key).fetchone() is not None

    def count(self):
        return self.run("SELECT COUNT(*) FROM jobs WHERE message IS NOT NULL").fetchone()[0]


class Bot:
    def __init__(self, token, cfg, store):
        self.api, self.cfg, self.store = f"https://api.telegram.org/bot{token}/", cfg, store
        if not store.get("channels_loaded"):
            for name in cfg["telegram_channels"]:
                store.run("INSERT OR IGNORE INTO channels(name) VALUES(?)", name)
            for url in cfg["feeds"]:
                store.run("INSERT OR IGNORE INTO feeds VALUES(?)", url)
            store.set("channels_loaded", 1)

    def call(self, method, **params):
        # Errors are rebuilt without the URL, because the URL contains the token.
        try:
            data = requests.post(self.api + method, json=params, timeout=70).json()
        except (requests.RequestException, ValueError) as e:
            raise ConnectionError(f"Telegram: {type(e).__name__}") from None
        if not data.get("ok"):
            wait = data.get("parameters", {}).get("retry_after")
            if wait:
                time.sleep(wait)
            raise ConnectionError(f"Telegram: {data.get('description')}")
        return data["result"]

    def send(self, text):
        self.call("sendMessage", chat_id=self.store.get("owner"), text=text, parse_mode="HTML",
                  link_preview_options={"is_disabled": True})

    def collect(self):
        """Queue new jobs. Returns (how many are new, problems)."""
        steps = [(f"@{n}", lambda n=n, last=last: self.from_channel(n, last)) for n, last in self.store.channels()]
        steps += [(f"RSS {i}", lambda u=u: self.from_feed(u)) for i, u in enumerate(self.store.feeds(), 1)]
        if self.cfg["mostaql"]:
            steps.append(("مستقل", lambda: self.from_site("مستقل", sources.mostaql(), self.cfg["project_words"])))
        if self.cfg["khamsat"]:
            steps.append(("خمسات", lambda: self.from_site("خمسات", sources.khamsat())))
        if self.cfg["freelancer_skill_ids"]:
            steps.append(("Freelancer", lambda: self.from_site("Freelancer", sources.freelancer(
                self.cfg["freelancer_skill_ids"], self.cfg["freelancer_countries"]))))
        if self.cfg["linkedin_enabled"]:
            steps.append(("LinkedIn", self.linkedin_with_rest))
        before, problems = self.store.count(), []
        for name, step in steps:
            try:
                step()
            except sources.SourceError as e:
                problems.append(f"{name}: {e}")
            except (KeyError, ValueError, TypeError, AttributeError) as e:
                # One site changing its format must not stop the others.
                problems.append(f"{name}: بيانات غير متوقعة ({type(e).__name__})")
        return self.store.count() - before, problems

    def queue(self, key, match, source, title, summary, url, *facts, posted=None, origin=None):
        lines = [f"<b>{WORK[match[1]]} | {CATEGORY[match[0]]}</b>", f"<b>{html.escape(title)}</b>"]
        lines += [html.escape(f) for f in facts if f]
        if summary:
            lines.append(html.escape(summary))
        lines.append(f"🔗 {html.escape(source)}: {html.escape(url)}")
        self.store.add_job(key, "\n".join(lines), match[1] == "freelance")

    def place_note(self, text, work):
        name = {"cairo": "القاهرة الكبرى", "gulf": "الخليج", "other_egypt": "مصر"}.get(filters.region(text, self.cfg))
        return f"📍 {name}" if name else "📍 المكان مش مكتوب" if work == "onsite" else ""

    def from_channel(self, name, last_seen):
        posts = sources.telegram_posts(name, last_seen, self.cfg["max_age_hours"])
        for p in posts:
            match = filters.classify_ad(p["text"], self.cfg, abroad=name in self.cfg["abroad_channels"])
            if match:
                # Keyed by text, so a job reposted in several channels arrives once.
                key = "tg:" + hashlib.sha256(filters.normalize(p["text"]).encode()).hexdigest()
                self.queue(key, match, f"@{name}", *filters.brief(p["text"], self.cfg), p["url"],
                           self.place_note(p["text"], match[1]), posted=p["date"], origin=filters.social_link(f"{p['link']} {p['text']}"))
        if posts:
            self.store.run("UPDATE channels SET last_seen=? WHERE name=?", posts[-1]["num"], name)

    def from_feed(self, url):
        for item in sources.feed_items(url):
            text = f"{item['title']}\n{item['text']}"
            match = filters.classify_ad(text, self.cfg, need_hiring=False)
            if match:
                self.queue("url:" + item["url"], match, urlsplit(item["url"]).netloc, item["title"],
                           filters.shorten(item["text"], 260), item["url"], self.place_note(text, match[1]))

    def from_site(self, name, items, extra_words=()):
        for p in items:
            text = f"{p['title']}\n{p['text']}"
            cat = filters.category(text, self.cfg, extra_words)
            other_field = filters.has_any(filters.normalize(p["title"]), self.cfg["other_field_words"])
            if cat and not other_field and sources.is_recent(
                    p["date"], self.cfg.get("site_max_age_hours", self.cfg["max_age_hours"])):
                budget = f"💰 {p['budget']}" if p.get("budget") else ""
                self.queue(f"{name}:{p['id']}", (cat, "freelance"), name, p["title"],
                           filters.shorten(p["text"], 260), p["url"], budget, posted=p["date"])

    def linkedin_with_rest(self):
        """After a refusal, leave LinkedIn alone for an hour."""
        if time.time() < float(self.store.get("linkedin_rest_until") or 0):
            raise sources.SourceError("رفض الطلبات مؤقتاً، هجرّب تاني خلال ساعة")
        if time.time() < float(self.store.get("linkedin_next") or 0):
            return
        self.store.set("linkedin_next", time.time() + self.cfg["linkedin_every_minutes"] * 60)
        try:
            self.from_linkedin()
        except sources.SourceError:
            self.store.set("linkedin_rest_until", time.time() + 3600)
            raise

    def from_linkedin(self):
        """A few requests per round, taking turns, because LinkedIn blocks quick bursts."""
        searches, start = self.cfg["linkedin_searches"], int(self.store.get("linkedin_turn") or 0)
        details_left = self.cfg["linkedin_details_per_round"]
        for turn in range(start, start + min(self.cfg["linkedin_searches_per_round"], len(searches))):
            for j in sources.linkedin_search(searches[turn % len(searches)], self.cfg["max_age_hours"]):
                key = "li:" + j["id"]
                if self.store.seen(key) or not filters.title_category(j["title"], self.cfg):
                    continue
                if not details_left:
                    return  # same search again next round, for the jobs left over
                details_left -= 1
                time.sleep(5)
                kind, description = sources.linkedin_details(j["id"])
                match = filters.classify_linkedin(j["title"], j["place"], kind, description, self.cfg)
                if match:
                    self.queue(key, match, "LinkedIn", j["title"], filters.shorten(description, 260), j["url"],
                               f"🏢 {j['company']} | 📍 {j['place']}", f"🕒 {kind}" if kind else "")
                else:
                    self.store.reject(key)
            self.store.set("linkedin_turn", (turn + 1) % len(searches))
            time.sleep(5)

    def deliver(self):
        """Freelance jobs go out first."""
        for key, message in self.store.run(
                "SELECT key, message FROM jobs WHERE sent=0 ORDER BY priority DESC, rowid").fetchall():
            self.send(message)
            self.store.run("UPDATE jobs SET sent=1 WHERE key=?", key)
            time.sleep(1)

    def check(self, report=False):
        new, problems = self.collect()
        print(time.strftime("%H:%M"), "new jobs:", new, "| problems:", problems or "none", flush=True)
        self.deliver()
        if report:
            note = f"خلصت البحث. شغل جديد: {new}"
            if problems:
                note += "\n\nمصادر ماقدرتش أقراها:\n" + "\n".join(problems)
            self.send(html.escape(note))

    def handle(self, message):
        chat, text = message["chat"], message.get("text", "").strip()
        owner = self.store.get("owner")
        if owner is None and text.startswith("/start") and chat["type"] == "private":
            self.store.set("owner", chat["id"])
        elif str(chat["id"]) != owner:
            return  # the bot is private to the first person who pressed Start
        parts = text.split()
        command = parts[0].split("@")[0].lower() if parts else ""
        arg = sources.clean_channel(parts[1]) if len(parts) > 1 else None
        if command == "/check":
            self.send("بدوّر… ممكن ياخد دقيقة أو اتنين.")
            self.check(report=True)
        elif command == "/channels":
            self.send("\n".join("@" + n for n, _ in self.store.channels()) or "مفيش قنوات. ضيف واحدة بـ /add")
        elif command in ("/add", "/remove") and not arg:
            self.send(f"اكتبها كده: {command} EngEg_com")
        elif command == "/add":
            try:
                sources.parse_channel(sources.fetch(f"https://t.me/s/{arg}"))
            except sources.SourceError as e:
                return self.send(f"ماقدرتش أضيف @{arg}: {html.escape(str(e))}")
            self.store.run("INSERT OR IGNORE INTO channels(name) VALUES(?)", arg)
            self.send(f"ضفت @{arg} ✅")
        elif command == "/remove":
            gone = self.store.run("DELETE FROM channels WHERE name=?", arg).rowcount
            self.send(f"شلت @{arg}" if gone else f"@{arg} مش في القائمة")
        elif command == "/feeds":
            self.send(html.escape("\n".join(self.store.feeds())) or "مفيش RSS. ضيف واحد بـ /feed")
        elif command in ("/feed", "/removefeed"):
            url = parts[1] if len(parts) > 1 else ""
            if not url.startswith("https://"):
                return self.send(f"ابعت اللينك مع الأمر: {command} https://...")
            if command == "/removefeed":
                gone = self.store.run("DELETE FROM feeds WHERE url=?", url).rowcount
                return self.send("شلته" if gone else "اللينك ده مش في القائمة")
            try:
                sources.feed_items(url)
            except sources.SourceError as e:
                return self.send(f"ماقدرتش أضيفه: {html.escape(str(e))}")
            self.store.run("INSERT OR IGNORE INTO feeds VALUES(?)", url)
            self.send("ضفته ✅")
        elif command in ("/pause", "/resume"):
            self.store.set("paused", int(command == "/pause"))
            self.send("وقفت التنبيهات. /resume عشان ترجع." if command == "/pause" else "رجعت أتابع ✅")
        else:
            self.send(HELP)

    def run_forever(self):
        print(f"Bot is running: open https://t.me/{self.call('getMe')['username']} and press Start", flush=True)
        offset, next_check = 0, 0
        while True:
            try:
                for u in self.call("getUpdates", offset=offset, timeout=25, allowed_updates=["message"]):
                    offset = u["update_id"] + 1
                    if "message" in u:
                        self.handle(u["message"])
                if self.store.get("owner") and self.store.get("paused") != "1" and time.time() >= next_check:
                    next_check = time.time() + self.cfg["check_every_minutes"] * 60
                    self.check()
            except ConnectionError as e:
                print(e, flush=True)
                time.sleep(10)


def load_token():
    path = HERE / "token.txt"
    token = os.environ.get("TELEGRAM_BOT_TOKEN") or (path.read_text().strip() if path.exists() else "")
    if not token:
        token = input("Paste the token you got from @BotFather, then press Enter: ").strip()
        path.write_text(token)
    return token


if __name__ == "__main__":
    config = json.loads((HERE / "config.json").read_text(encoding="utf-8"))
    try:
        Bot(load_token(), config, Store(HERE / "jobs.db")).run_forever()
    except KeyboardInterrupt:
        pass
    except ConnectionError as e:
        sys.exit(f"{e}\nCheck your internet connection, or delete token.txt and enter the token again.")
