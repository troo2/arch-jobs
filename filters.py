"""Decides whether a job is worth sending, and how to label it."""
import re

_ARABIC = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ى": "ي", "ة": "ه", "ـ": None})


def normalize(text):
    text = re.sub(r"[\u064b-\u0652\u200b-\u200f\u202a-\u202e]", "", text.lower())
    return re.sub(r"\s+", " ", text.translate(_ARABIC).replace("_", " "))


def has_any(text, words, exact=False):
    """`text` must be normalized. Arabic words may carry a prefix (ال، ب، و) and,
    unless `exact`, a suffix. `exact` keeps الرياض from matching الرياضة."""
    for word in words:
        w = re.escape(normalize(word))
        if re.search(r"[a-z]", w):
            if re.search(rf"(?<![a-z0-9]){w}(?![a-z0-9])", text):
                return True
        else:
            end = r"(?![\u0621-\u064a])" if exact else ""
            if re.search(rf"(?<![\u0621-\u064a0-9])[وف]?(?:ال|لل|بال|ب|ل)?{w}{end}", text):
                return True
    return False


def category(text, cfg, extra=()):
    t = normalize(text)
    if has_any(t, cfg["exclude_words"]):
        return None
    if has_any(t, cfg["interior_words"]):
        return "interior"
    return "drawings" if has_any(t, [*cfg["drawings_words"], *extra]) else None


def region(text, cfg):
    t = normalize(text)
    for name in ("cairo", "gulf", "other_egypt"):
        if has_any(t, cfg[f"{name}_places"], exact=True):
            return name
    return None


def is_freelance(text, cfg):
    return has_any(normalize(text), cfg["freelance_words"], exact=True)


def is_remote(text, cfg):
    return has_any(normalize(text), cfg["remote_words"])


def onsite_ok(text, cfg):
    """On-site work is wanted in Greater Cairo only. An ad that names no place passes."""
    return region(text, cfg) in ("cairo", None)


def classify_ad(text, cfg, need_hiring=True, abroad=False):
    """(category, work) for a free-text ad, or None. Both kinds of work may be
    freelance, remote from anywhere, or on-site in Greater Cairo."""
    if need_hiring and not has_any(normalize(text), cfg["hiring_words"]):
        return None
    cat = category(text, cfg)
    if cat and is_freelance(text, cfg):
        return cat, "freelance"
    wanted = cat == "interior" or (cat and technical_line(text, cfg))
    if wanted and is_remote(text, cfg):
        return cat, "remote"
    # `abroad`: the channel covers another country, so an ad must say it is in Cairo.
    ok = region(text, cfg) == "cairo" if abroad else onsite_ok(text, cfg)
    return (cat, "onsite") if wanted and ok else None


def technical_line(text, cfg):
    """The line that names an architectural job. Civil or electrical ads often
    mention AutoCAD or an architecture degree, so those lines do not count."""
    for line in text.splitlines():
        t = normalize(line)
        if len(t) <= 100 and t.count("#") < 2 and has_any(t, cfg["technical_job_words"]) and not has_any(
                t, cfg["requirement_words"] + cfg["other_field_words"]):
            return line
    return None


def classify_linkedin(title, place, employment, description, cfg):
    """LinkedIn ignores its job-type filters for visitors, so the type comes from the job page."""
    cat = title_category(title, cfg)
    if not cat:
        return None
    text = f"{title}\n{description}"
    short_term = employment.lower() in ("contract", "part-time", "temporary")
    in_gulf = region(place, cfg) == "gulf"
    # A Gulf "contract" is usually a relocation job, so there it must also be remote.
    if is_freelance(text, cfg) or (short_term and (not in_gulf or has_any(normalize(text), cfg["remote_words"]))):
        return cat, "freelance"
    if is_remote(f"{text}\n{place}", cfg):
        return cat, "remote"
    return (cat, "onsite") if region(place, cfg) == "cairo" else None


def title_category(title, cfg):
    return None if has_any(normalize(title), cfg["other_field_words"]) else category(title, cfg)


def brief(text, cfg, limit=260):
    """(headline, short summary). The headline is the first line that names the job."""
    lines = [re.sub(r"\s+", " ", l).strip(" -•*–\u200f\u200e") for l in text.splitlines()]
    lines = [l for l in lines if len(l) > 2]
    if not lines:
        return "", ""
    words = cfg["interior_words"] + cfg["drawings_words"]
    named = None if has_any(normalize(text), cfg["interior_words"]) else technical_line("\n".join(lines), cfg)
    i = lines.index(named) if named else next((n for n, l in enumerate(lines) if has_any(normalize(l), words)), 0)
    rest = " • ".join(lines[i + 1:] or lines[:i])
    return shorten(clean_title(lines[i]), 120), shorten(rest, limit)


def clean_title(line):
    """Drop list numbers, bullets and emoji in front of a title."""
    return re.sub(r"^[^\w(]*(?:\d+[^\w\s(]+\s*)?[^\w(]*", "", line) or line


def social_link(text):
    """The original post, when a channel reposts it from another network."""
    m = re.search(r"https://(?:www\.|m\.|web\.)?(?:(?:facebook|instagram|threads|linkedin|x)\.(?:com|net)|lnkd\.in)/[^\s<>\"']+", text)
    return m.group(0) if m else None


def shorten(text, limit):
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + "…"
