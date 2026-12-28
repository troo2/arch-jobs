import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import bot
import filters
import sources

CFG = json.loads((Path(__file__).parent / "config.json").read_text(encoding="utf-8"))
CFG["linkedin_enabled"] = CFG["mostaql"] = True


NOW = datetime.now(timezone.utc).isoformat()


@pytest.mark.parametrize("text,want", [
    ("مطلوب مهندس ديكور فريلانس", ("interior", "freelance")),
    ("مطلوب مهندس ديكور فري لانس للعمل من دبي", ("interior", "freelance")),
    ("مطلوب مصمم داخلي - التصميم الداخلي في الموقع بالتجمع", ("interior", "onsite")),
    ("مطلوب للتعيين مهندسة ديكور بالقاهرة", ("interior", "onsite")),
    ("مطلوب مهندس ديكور", ("interior", "onsite")),
    ("مطلوب مهندس ديكور بالرياض", None),
    ("مطلوب مهندس ديكور بالاسكندرية", None),
    ("Hiring interior designer, remote full time", ("interior", "remote")),
    ("مطلوب مهندس معماري للعمل عن بعد لمكتب بالرياض", ("drawings", "remote")),
    ("مطلوب مهندس مدني عن بعد", None),
    ("We are hiring a freelance architect for shop drawings", ("drawings", "freelance")),
    ("مطلوب مهندس معمارى أوتوكاد بالقطعة", ("drawings", "freelance")),
    ("مطلوب مهندس معماري دوام كامل بالقاهرة", ("drawings", "onsite")),
    ("مطلوب للتعيين\nرسام أوتوكاد معماري\nمدينة نصر", ("drawings", "onsite")),
    ("مطلوب مهندس معماري بالرياض", None),
    ("مطلوب مهندس مدني مكتب فني\nاجادة اوتوكاد\nالقاهرة", None),
    ("مطلوب مهندس موقع\nبكالوريوس هندسة معمارية\nالقاهرة", None),
    ("مطلوب مهندس مدني فريلانس", None),
    ("مطلوب مهندس معماري للعمل بالمشروعات السكنية", ("drawings", "onsite")),
    ("مطلوب مهندس مدني خبرة تشطيبات بمدينة نصر", None),
    ("مهندس ديكور ابحث عن عمل", None),
    ("كورس انتريور ديزاين، مطلوب التسجيل", None),
    ("شاهد أجمل تصميمات الديكور", None),
    ("عاوزه مهندس رسومات تنفيذيه للتصميم الداخلي وحساب كميات", ("interior", "onsite")),
    ("مهندس ديكور وعاوز شغل في القاهرة", None),
])
def test_ads(text, want):
    assert filters.classify_ad(text, CFG) == want


@pytest.mark.parametrize("title,place,kind,desc,want", [
    ("Interior Designer", "New Cairo, Cairo, Egypt", "Full-time", "", ("interior", "onsite")),
    ("Interior Designer", "Alexandria, Egypt", "Full-time", "", None),
    ("Interior Designer", "Riyadh, Saudi Arabia", "Full-time", "", None),
    ("Interior Designer", "Riyadh, Saudi Arabia", "Contract", "on site", None),
    ("Interior Designer", "Riyadh, Saudi Arabia", "Contract", "Fully remote", ("interior", "freelance")),
    ("Architect", "Dubai, United Arab Emirates", "Full-time", "This is a freelance role", ("drawings", "freelance")),
    ("Architectural Draftsman", "Cairo, Egypt", "Part-time", "", ("drawings", "freelance")),
    ("Architectural Draftsman", "Cairo, Egypt", "Full-time", "", ("drawings", "onsite")),
    ("Senior Solution Architect", "Cairo, Egypt", "Contract", "", None),
])
def test_linkedin(title, place, kind, desc, want):
    assert filters.classify_linkedin(title, place, kind, desc, CFG) == want


def test_shared_linkedin_post_is_read():
    page = tg_page((7, "https://lnkd.in/p/abc")).replace("<time", '''<a class="tgme_widget_message_link_preview"
        href="https://lnkd.in/p/abc"><div class="link_preview_title">Some Person | LinkedIn</div>
        <div class="link_preview_description">We are hiring<br>Freelance Interior Designer</div></a><time''')
    post = sources.parse_channel(page)[0]
    assert "Some Person" not in post["text"]
    assert filters.classify_ad(post["text"], CFG) == ("interior", "freelance")
    assert filters.brief(post["text"], CFG)[0] == "Freelance Interior Designer"
    assert filters.social_link(post["link"]) == "https://lnkd.in/p/abc"


def test_channel_from_another_country():
    ad = "مطلوب مهندس معماري"
    assert filters.classify_ad(ad, CFG) == ("drawings", "onsite")
    assert filters.classify_ad(ad, CFG, abroad=True) is None
    assert filters.classify_ad(ad + " بالقاهرة", CFG, abroad=True) == ("drawings", "onsite")


def test_clean_title():
    for raw in ("2\ufe0f\u20e3 مهندس معماري", "10- مهندس معماري", "📢 مهندس معماري", "1. مهندس معماري", "مهندس معماري"):
        assert filters.clean_title(raw) == "مهندس معماري"
    assert filters.clean_title("3D designer") == "3D designer"


def test_social_link():
    assert filters.social_link("مطلوب\nhttps://www.facebook.com/share/1A/\nالان") == "https://www.facebook.com/share/1A/"
    assert filters.social_link("https://facebook.com.evil.net/x") is None


def test_places_are_whole_words():
    assert filters.region("مطلوب مدرب الرياضة", CFG) is None
    assert filters.region("العمل بالرياض", CFG) == "gulf"


def tg_page(*posts):
    return '<div class="tgme_channel_info"></div>' + "".join(
        f'<div class="tgme_widget_message" data-post="chan/{n}"><div class="tgme_widget_message_text">{t}</div>'
        f'<time datetime="{NOW}"></time></div>' for n, t in posts)


def card(i, title, place):
    return (f'<div class="base-card base-search-card" data-entity-urn="urn:li:jobPosting:{i}">'
            f'<h3 class="base-search-card__title">{title}</h3><h4 class="base-search-card__subtitle">A &amp; Co</h4>'
            f'<span class="job-search-card__location">{place}</span></div>')


FEED = """<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Freelance &lt;b&gt;interior&lt;/b&gt; designer</title>
<link href="https://www.google.com/url?rct=j&amp;url=https://facebook.com/x/1&amp;ct=ga"/><content>Dubai</content></entry></feed>"""


def pages(url, params=None):
    if "jobPosting/" in url:
        return ('<li class="description__job-criteria-item"><h3>Employment type</h3>'
                '<span class="description__job-criteria-text">Full-time</span></li>'
                '<div class="show-more-less-html__markup">Design homes</div>')
    if "linkedin" in url:
        return card(77, "Interior Designer", "Cairo, Egypt") + card(78, "Accountant", "Cairo, Egypt")
    if "mostaql" in url:
        return "".join(f'<table><tr class="project-row"><td><h2><a href="https://mostaql.com/project/{i}-x">{t}</a></h2>'
                       f'<time datetime="{d}"></time><p class="project__brief">b</p></td></tr></table>'
                       for i, t, d in ((1, "مخطط معماري", NOW), (2, "تصميم الكتروميكانيك منزل", NOW),
                                       (3, "مخطط معماري", "2020-01-01 00:00:00")))
    if "khamsat" in url:
        return f'<li class="row-item"><h3><a href="/requests/9-x">تصميم ديكور</a></h3><time datetime="{NOW}"></time></li>'
    if "freelancer" in url:
        return json.dumps({"result": {"projects": [{
            "id": 5, "seo_url": "interior-design/plan-5", "title": "Interior plan", "description": "d", "type": "fixed", "currency": {"code": "USD"},
            "time_submitted": datetime.now().timestamp(), "budget": {"minimum": 30.0, "maximum": 250.0}}]}})
    if "alerts" in url:
        return FEED
    return tg_page((5, "مطلوب مهندس ديكور فريلانس<br>&lt;القاهرة&gt;"), (6, "مطلوب محاسب"))


@pytest.fixture
def b(tmp_path, monkeypatch):
    b = bot.Bot("T", CFG, bot.Store(tmp_path / "x.db"))
    b.out = []
    monkeypatch.setattr(b, "call", lambda m, **p: b.out.append(p["text"]))
    monkeypatch.setattr(bot.time, "sleep", lambda s: None)
    monkeypatch.setattr(sources, "fetch", pages)
    return b


def msg(text, chat=1):
    return {"chat": {"id": chat, "type": "private"}, "text": text}


def jobs(b):
    return [t for t in b.out if "🔗" in t]


def test_flow(b):
    b.handle(msg("/start"))
    b.handle(msg("/feed https://www.google.com/alerts/feeds/1/2"))
    b.handle(msg("/check"))
    sent = jobs(b)
    links = [t.rsplit(" ", 1)[1] for t in sent]
    assert sorted(links) == sorted([
        "https://t.me/chan/5", "https://facebook.com/x/1", "https://mostaql.com/project/1",
        "https://khamsat.com/requests/9", "https://www.freelancer.com/projects/interior-design/plan-5",
        "https://www.linkedin.com/jobs/view/77"])
    assert "On-site" in sent[-1] and all("فري لانس" in t for t in sent[:-1])  # freelance first
    assert any("&lt;القاهرة&gt;" in t for t in sent) and any("30-250 USD" in t for t in sent)
    assert "شغل جديد: 6" in b.out[-1] and "ماقدرتش" not in b.out[-1]
    b.out.clear()
    b.handle(msg("/check"))
    assert not jobs(b)
    b.out.clear()
    b.handle(msg("/channels", chat=2))
    assert b.out == []


def test_failed_send_is_retried(b, monkeypatch):
    b.store.set("owner", 1)
    b.store.add_job("k", "hello", True)
    good = b.call

    def bad(m, **p):
        raise ConnectionError("x")
    monkeypatch.setattr(b, "call", bad)
    with pytest.raises(ConnectionError):
        b.deliver()
    monkeypatch.setattr(b, "call", good)
    b.deliver()
    assert b.out == ["hello"]


def test_one_broken_source_does_not_stop_the_rest(b, monkeypatch):
    def some(url, params=None):
        if "linkedin" in url:
            raise sources.SourceError("429")
        return "{}" if "freelancer" in url else "<html></html>" if "mostaql" in url else pages(url, params)
    monkeypatch.setattr(sources, "fetch", some)
    b.handle(msg("/start"))
    b.handle(msg("/check"))
    assert len(jobs(b)) == 2
    for name in ("LinkedIn: 429", "Freelancer:", "مستقل:"):
        assert name in b.out[-1]


def test_linkedin_leftovers_wait_for_next_round(b, monkeypatch):
    monkeypatch.setitem(CFG, "linkedin_details_per_round", 1)
    monkeypatch.setattr(sources, "fetch", lambda u, p=None: pages(u) if "jobPosting/" in u else
                        card(1, "Interior Designer", "Cairo") + card(2, "Interior Designer", "Giza"))
    b.from_linkedin()
    assert b.store.count() == 1
    b.from_linkedin()
    assert b.store.count() == 2


def test_channel_names():
    for s in ("@EngEg_com", "EngEg_com", "https://t.me/s/EngEg_com", "t.me/EngEg_com/125"):
        assert sources.clean_channel(s) == "EngEg_com"
    assert sources.clean_channel("https://t.me/+abc") is None


def test_linkedin_rests_after_refusal(b, monkeypatch):
    calls = []

    def refuse(url, params=None):
        calls.append(url)
        raise sources.SourceError("429")
    monkeypatch.setattr(sources, "fetch", refuse)
    for _ in range(2):
        with pytest.raises(sources.SourceError):
            b.linkedin_with_rest()
    assert len(calls) == 1


def test_linkedin_runs_less_often(b, monkeypatch):
    runs = []
    monkeypatch.setattr(b, "from_linkedin", lambda: runs.append(1))
    b.linkedin_with_rest()
    b.linkedin_with_rest()
    assert runs == [1]


def test_site_update_merges(tmp_path, monkeypatch):
    import update_site
    monkeypatch.setattr(sources, "fetch", pages)
    monkeypatch.setattr(bot.time, "sleep", lambda s: None)
    out = tmp_path / "jobs.json"
    update_site.update(out)
    first = json.loads(out.read_text(encoding="utf-8"))
    assert len(first["jobs"]) == 4 and not first["problems"]
    assert len({j["id"] for j in first["jobs"]}) == 4
    first["jobs"].append({**first["jobs"][0], "id": "old", "key": "old", "title": "old", "posted": (
        datetime.now(timezone.utc) - timedelta(days=5, hours=1)).isoformat()})
    out.write_text(json.dumps(first), encoding="utf-8")
    first["jobs"].pop()  # older than five days, so the next update removes it
    update_site.update(out)
    assert [j["id"] for j in json.loads(out.read_text(encoding="utf-8"))["jobs"]] == [j["id"] for j in first["jobs"]]
