"""Read-only job feeds for practice. No candidate or session data leaves the app."""

import asyncio
import re
import time
from functools import partial
from html.parser import HTMLParser
from urllib.parse import urlsplit

import httpx

from config import _is_valid_api_key, settings

SAVUNMA = "Savunma Kariyer"
SEARCH = {
    "LinkedIn": ("tr.linkedin.com", "/jobs/view/"),
    "Kariyer.net": ("www.kariyer.net", "/is-ilani/"),
}
EMPLOYERS = {"Peak": "peakgames", "Dream Games": "dreamgames"}
SOFTWARE_ROLE = re.compile(
    r"yazılım|software (?:development |test |design )?(?:engineer|developer|architect)|"
    r"\bdeveloper\b|\b(?:back[ -]?end|front[ -]?end|full[ -]?stack|embedded|"
    r"ios|android|machine learning|ai|data|game|platform|devops) engineer|"
    r"görüntü işleme|gömülü sistem|yapay zek[aâ] mühendisi",
    re.I,
)


class _Text(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self.hidden = False

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.hidden = True
        elif tag in ("p", "div", "li", "br", "h1", "h2", "h3", "h4", "ul", "ol"):
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.hidden = False

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def plain(html):
    parser = _Text()
    parser.feed(html)
    parser.close()
    lines = (" ".join(line.split()) for line in "".join(parser.parts).splitlines())
    return "\n".join(filter(None, lines))[:10000]


def _string(value):
    return " ".join(value.split())[:200] if isinstance(value, str) else ""


def _posting(source, title, company, location, description, url):
    title = _string(title)
    company = _string(company)
    if not SOFTWARE_ROLE.search(title) or re.search(
        r"business developer|yazılım satış", title, re.I
    ):
        return None
    if not isinstance(description, str):
        return None
    text = plain(description)
    if len(text) < 40:
        return None
    return dict(
        source=source,
        title=title,
        company=company,
        location=_string(location),
        description=text,
        url=url,
    )


def _savunma(row):
    job_id = row.get("id")
    if not re.fullmatch("[a-zA-Z0-9_-]{1,100}", str(job_id or "")):
        return None
    if row.get("deleted") or row.get("visible") is False:
        return None
    return _posting(
        SAVUNMA,
        row.get("jobTitle"),
        row.get("companyName"),
        row.get("jobLocation"),
        row.get("jobDescription"),
        f"https://savunmakariyer.com/ilanlar?selectedJob={job_id}",
    )


def _lever(row, company):
    job_id = row.get("id")
    if not re.fullmatch("[a-zA-Z0-9-]{1,100}", str(job_id or "")):
        return None
    parts = [row.get("description") or row.get("descriptionPlain") or ""]
    for section in row.get("lists") or []:
        parts.extend([section.get("text") or "", section.get("content") or ""])
    location = (row.get("categories") or {}).get("location")
    if location in ("Full-time", "Part-time", "Internship"):
        location = ""
    return _posting(
        "Lever",
        row.get("text"),
        company,
        location,
        "\n".join(parts),
        f"https://jobs.lever.co/{EMPLOYERS[company]}/{job_id}",
    )


def _search(row, source):
    host, path = SEARCH[source]
    url = urlsplit(row.get("url", ""))
    if url.scheme != "https" or url.netloc != host or not url.path.startswith(path):
        return None
    if not re.fullmatch(r"[^/\\]+\d/?", url.path[len(path) :]):
        return None
    content = row.get("content") or ""
    if re.search(
        r"no longer accepting applications|artık başvuru kabul|ilan süresi dol", content, re.I
    ):
        return None
    # Search snippets may contain only recommendations below the actual posting.
    content = re.split(
        r"(?im)^\s*(?:-\s*)?#{1,4}\s*(?:diğer görüntülenenler|benzer iş ilanları|"
        r"people also viewed|similar jobs)\b",
        content,
        maxsplit=1,
    )[0].strip()
    heading, _, body = content.partition("\n")
    role = _string(heading.removeprefix("# ")) if heading.startswith("# ") else ""
    title = _string(row.get("title")).split(" | ")[0]
    if role and role in title:
        content = body
    else:
        role = ""
    company = location = ""
    if source == "LinkedIn":
        content = re.sub(r"(?im)^#{1,4} .*?(?:oturum açın|sign in to .*)$", "", content)
        if " — " in title and title != role:
            title, _, location = title.rpartition(" — ")
        if role and title.startswith(role):
            company = title[len(role) :].removeprefix(" - ").removeprefix(" at ")
            title = role
        else:
            title, _, company = title.partition(" - ")
    else:
        title = re.split(r" İş İlanı\b", title, flags=re.I)[0]
        if role and title.endswith(role):
            company = title.removesuffix(role).strip()
            title = role
    return _posting(
        source, title, company, location, content, url._replace(query="", fragment="").geturl()
    )


async def _fetch(client, source):
    if source == SAVUNMA:
        response = await client.post(
            "https://savunmakariyer.com/api/career-core/public/jobs",
            json={"page": 1, "size": 50, "sortDirection": "DESC"},
        )
        rows = response.raise_for_status().json()["data"]["content"]
        parse = _savunma
    elif source in SEARCH:
        domain, path = SEARCH[source]
        response = await client.post(
            "https://api.tavily.com/search",
            json={
                "query": f"site:{domain}{path} yazılım mühendisi software engineer Türkiye aranan nitelikler",
                "include_domains": [domain],
                "time_range": "month",
                "max_results": 10,
                "chunks_per_source": 3,
            },
            headers={"Authorization": f"Bearer {settings.TAVILY_API_KEY.strip()}"},
        )
        rows = response.raise_for_status().json()["results"]
        parse = partial(_search, source=source)
    else:
        response = await client.get(
            f"https://api.lever.co/v0/postings/{EMPLOYERS[source]}?mode=json"
        )
        rows = response.raise_for_status().json()
        parse = partial(_lever, company=source)

    if not isinstance(rows, list):
        raise ValueError("Invalid job feed")
    jobs = []
    for row in rows[:100]:
        try:
            job = parse(row)
        except (ValueError, TypeError, AttributeError, AssertionError):
            continue
        if job:
            jobs.append(job)
    return jobs


# Only fixed feeds are cached. A failed feed can retry independently after a minute.
_cache = {}
_lock = asyncio.Lock()


async def _refresh(client, source):
    try:
        jobs = await asyncio.wait_for(_fetch(client, source), timeout=10)
    except (httpx.HTTPError, asyncio.TimeoutError, ValueError, TypeError, KeyError):
        _cache[source] = (time.monotonic() + 60, None)
    else:
        _cache[source] = (time.monotonic() + 1800, jobs)


async def catalog():
    sources = [SAVUNMA, *EMPLOYERS]
    enabled = _is_valid_api_key(settings.TAVILY_API_KEY)
    if enabled:
        sources.extend(SEARCH)
    async with _lock:
        stale = [s for s in sources if s not in _cache or _cache[s][0] <= time.monotonic()]
        if stale:
            async with httpx.AsyncClient(timeout=8) as client:
                await asyncio.gather(*(_refresh(client, s) for s in stale))
        jobs = {}
        failed = []
        for source in sources:
            rows = _cache[source][1]
            if rows is None:
                failed.append(source)
            for job in rows or []:
                jobs[job["url"]] = job
        return {"jobs": list(jobs.values()), "failed": failed, "search_enabled": enabled}
