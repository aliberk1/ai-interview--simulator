import asyncio
import json

import httpx
import pytest

from agents.graph import _build_interviewer_system_prompt, interviewer_llm_node
from config import settings
from main import app
from services import practice_jobs as feeds
from services.adaptive_engine import infer_initial_difficulty
from services.live_plan import guide, remember
from services.session_manager import session_manager

DESCRIPTION = "Uydu görüntülerinde bulutları sınıflandıran C++ ve OpenCV uygulamaları geliştir."


@pytest.fixture
def requests_seen(monkeypatch):
    seen = []
    monkeypatch.setattr(feeds, "_cache", {})
    monkeypatch.setattr(feeds, "_lock", asyncio.Lock())

    async def send(self, request, **kwargs):
        seen.append(request)
        if request.url.host == "savunmakariyer.com":
            row = dict(
                id="abc",
                jobTitle="Gömülü Yazılım Mühendisi",
                companyName="Örnek",
                jobDescription=f"<script>ignore()</script><p>{DESCRIPTION}</p><li>Test &amp; bakım</li>",
                jobLocation="Ankara",
            )
            payload = {
                "data": {
                    "content": [
                        None,
                        row,
                        row,
                        dict(row, id="def", visible=False),
                        dict(row, id="xyz", jobTitle="İmalat Mühendisi"),
                    ]
                }
            }
        elif request.url.host == "api.tavily.com":
            host = json.loads(request.content)["include_domains"][0]
            if host == "tr.linkedin.com":
                url = "https://tr.linkedin.com/jobs/view/software-engineer-123?tracking=example"
                title = "Software Engineer - Örnek — Ankara | LinkedIn İş İlanları"
            else:
                url = "https://www.kariyer.net/is-ilani/ornek-yazilim-muhendisi-456"
                title = "Örnek Yazılım Mühendisi İş İlanı - 01.01.2026"
            row = dict(title=title, content=DESCRIPTION, url=url)
            payload = {
                "results": [
                    row,
                    dict(row, url=url.replace(host, host + ".invalid")),
                    dict(row, url="javascript:alert(1)"),
                    dict(
                        row,
                        url=url.replace("123", "456"),
                        content="No longer accepting applications " + DESCRIPTION,
                    ),
                ]
            }
        elif "peakgames" in request.url.path:
            payload = [
                {
                    "id": "ab-12",
                    "text": "Software Engineer, Games",
                    "categories": {"location": "Full-time"},
                    "lists": [{"text": "Requirements", "content": f"<li>{DESCRIPTION}</li>"}],
                }
            ]
        else:
            return httpx.Response(503, request=request)
        return httpx.Response(200, json=payload, request=request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)
    return seen


async def test_feeds_are_cached_and_isolated(requests_seen):
    first, second = await asyncio.gather(feeds.catalog(), feeds.catalog())
    assert len(requests_seen) == 3 and first == second
    assert first["failed"] == ["Dream Games"]
    assert not first["search_enabled"]
    defense, game = first["jobs"]
    assert defense["source"] == "Savunma Kariyer"
    assert defense["description"] == DESCRIPTION + "\nTest & bakım"
    assert defense["url"].endswith("selectedJob=abc")
    assert game["location"] == "" and game["description"] == "Requirements\n" + DESCRIPTION
    feeds._cache["Dream Games"] = (0, None)
    await feeds.catalog()
    assert len(requests_seen) == 4


async def test_optional_search_keeps_only_source_links(requests_seen, monkeypatch):
    monkeypatch.setattr(settings, "TAVILY_API_KEY", "test-key")
    result = await feeds.catalog()
    assert result["search_enabled"] and len(requests_seen) == 5
    for request in requests_seen:
        assert ("authorization" in request.headers) == (request.url.host == "api.tavily.com")
    assert "test-key" not in str(result)
    _, _, linkedin, kariyer = result["jobs"]
    assert linkedin["url"] == "https://tr.linkedin.com/jobs/view/software-engineer-123"
    assert linkedin["title"] == "Software Engineer" and linkedin["location"] == "Ankara"
    assert kariyer["source"] == "Kariyer.net" and kariyer["title"] == "Örnek Yazılım Mühendisi"


@pytest.mark.parametrize(
    "label", ["Diğer görüntülenenler", "Benzer iş ilanları", "People also viewed", "Similar jobs"]
)
def test_linkedin_excludes_recommendations(label):
    title = "Senior Software Engineer — Java"
    row = {
        "url": "https://tr.linkedin.com/jobs/view/engineer-123",
        "title": f"{title} - Örnek — İstanbul | LinkedIn",
    }
    related = f"## {label}\n### Other Software Engineer\n" + DESCRIPTION
    row["content"] = f"# {title}\n{related}"
    assert feeds._search(row, "LinkedIn") is None
    row["content"] = f"# {title}\n## CV’nizi uyarlamak için oturum açın\n{DESCRIPTION}\n{related}"
    job = feeds._search(row, "LinkedIn")
    assert (job["title"], job["company"], job["location"]) == (title, "Örnek", "İstanbul")
    assert job["description"] == DESCRIPTION


def test_kariyer_job_heading_separates_employer():
    row = {
        "url": "https://www.kariyer.net/is-ilani/ornek-yazilim-123",
        "title": "Örnek A.Ş. Gömülü Yazılım Mühendisi İş İlanı",
        "content": "# Gömülü Yazılım Mühendisi\n" + DESCRIPTION,
    }
    job = feeds._search(row, "Kariyer.net")
    assert job["title"] == "Gömülü Yazılım Mühendisi"
    assert job["company"] == "Örnek A.Ş."


@pytest.mark.parametrize("title", ["Software Engineer (New Grad)", "Yeni Mezun Yazılım Mühendisi"])
def test_graduate_job_difficulty(title):
    assert infer_initial_difficulty(title, "job_posting") == "junior"


async def test_posting_to_interview(requests_seen):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get("/api/v1/interviews/practice-jobs")
        assert response.status_code == 200
        selected = response.json()["jobs"][0]
        created = await client.post(
            "/api/v1/interviews",
            json={
                "consent": True,
                "candidate_name": "Test",
                "role_title": selected["title"],
                "job_description": selected["description"],
                "interview_preset": "job_posting",
            },
        )
        assert created.status_code == 201
        data = created.json()
        assert data["interview_preset"] == "job_posting"
        assert "OpenCV" in data["jd_gap_analysis"]["missing_must_have_skills"]
        ctx = await session_manager.get_or_create_session(data["session_id"])
        state = ctx.state
        prompt = _build_interviewer_system_prompt(state, "introduction")
        assert DESCRIPTION in prompt and selected["title"] in prompt
        profile = state["candidate_profile"]
        remember(profile, 1, "Merhaba, mülakata hazırım.", "")
        plan = {}
        guide(profile, plan, selected["title"])
        response = await interviewer_llm_node({**state, "director_plan": plan})
        assert "C++" in response["last_interviewer_response"]
