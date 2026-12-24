import json

import httpx
import pytest

from services import elevenlabs_avatar as avatar


def test_image_only_request_and_download(monkeypatch):
    png = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" + (1024).to_bytes(4, "big") * 2
    monkeypatch.setattr(avatar, "sleep", lambda _: None)

    def provider(request):
        if request.url.host == "storage.example":
            assert "xi-api-key" not in request.headers
            return httpx.Response(200, content=png)
        assert request.headers["xi-api-key"] == "fake"
        if request.method == "POST":
            assert str(request.url) == avatar.ENDPOINT
            assert set(json.loads(request.content)) == {"model_id", "prompt", "aspect_ratio", "resolution"}
            return httpx.Response(200, json={"status": "pending", "id": "test"})
        assert str(request.url) == avatar.ENDPOINT + "/test"
        return httpx.Response(200, json={"status": "completed", "content_url": "https://storage.example/img"})

    with httpx.Client(transport=httpx.MockTransport(provider)) as client:
        assert avatar.generate(client, "fake") == png


def test_missing_image_permission_does_not_retry_or_save(monkeypatch, tmp_path):
    requests = []

    def reject(request):
        requests.append(request)
        return httpx.Response(401)

    client = httpx.Client(transport=httpx.MockTransport(reject))
    monkeypatch.setattr(avatar.httpx, "Client", lambda **kwargs: client)
    monkeypatch.setattr(avatar, "OUTPUT", tmp_path / "interviewer.png")
    monkeypatch.setattr(avatar.settings, "ELEVENLABS_API_KEY", "offline-elevenlabs")
    with pytest.raises(SystemExit, match="401"):
        avatar.main()
    assert len(requests) == 1
    assert not avatar.OUTPUT.exists()
