import io

import httpx
import pytest

from main import app
from services.replay_coaching_service import build_session_replay_payload
from services.storage_service import RecordingStorageService, storage_service


def test_local_recording_save_load_list_and_delete(tmp_path):
    svc = RecordingStorageService(base_dir=tmp_path)
    meta = svc.save_turn_recording(
        session_id="sess-rec-1",
        turn_index=2,
        data=b"RIFF\x00\x00\x00\x00WAVEfmt ",
        content_type="audio/wav",
        started_at_ms=1500,
        duration_ms=4200,
    )
    assert meta["backend"] == "local"
    assert meta["recording_url"] == "/api/v1/interviews/sess-rec-1/turns/2/recording"
    assert meta["duration_ms"] == 4200

    loaded = svc.load_turn_recording("sess-rec-1", 2)
    assert loaded is not None
    raw, loaded_meta = loaded
    assert raw.startswith(b"RIFF")
    assert loaded_meta["content_type"] == "audio/wav"

    listing = svc.list_turn_recordings("sess-rec-1")
    assert 2 in listing

    with pytest.raises(ValueError):
        svc.save_turn_recording("../escape", 1, b"abc", "audio/webm")
    with pytest.raises(ValueError):
        svc.save_turn_recording("sess-rec-1", 1, b"abc", "application/pdf")

    deleted = svc.delete_session_recordings("sess-rec-1")
    assert deleted
    assert svc.load_turn_recording("sess-rec-1", 2) is None


def test_s3_recording_adapter_roundtrip():
    bucket_store = {}

    class FakeS3:
        def put_object(self, Bucket, Key, Body, ContentType):
            bucket_store[(Bucket, Key)] = (Body, ContentType)

        def get_object(self, Bucket, Key):
            body, _ = bucket_store[(Bucket, Key)]
            return {"Body": io.BytesIO(body)}

    svc = RecordingStorageService(s3_client=FakeS3())
    meta = svc.save_turn_recording("s3-sess", 1, b"webm-bytes", "audio/webm")
    assert meta["backend"] == "s3"
    loaded = svc.load_turn_recording("s3-sess", 1)
    assert loaded is not None
    assert loaded[0] == b"webm-bytes"


async def test_recording_upload_stream_endpoints_and_replay_payload(tmp_path, monkeypatch):
    monkeypatch.setattr(storage_service, "_base_dir", tmp_path)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        up = await client.post(
            "/api/v1/interviews/sess-api-rec/turns/1/recording",
            files={"file": ("turn1.webm", b"OggS-audio-data", "audio/webm")},
            data={"started_at_ms": "100", "duration_ms": "3200"},
        )
        assert up.status_code == 201
        assert up.json()["recording_url"] == "/api/v1/interviews/sess-api-rec/turns/1/recording"

        get_res = await client.get("/api/v1/interviews/sess-api-rec/turns/1/recording")
        assert get_res.status_code == 200
        assert get_res.content == b"OggS-audio-data"
        assert get_res.headers["content-type"].startswith("audio/webm")

        missing = await client.get("/api/v1/interviews/sess-api-rec/turns/9/recording")
        assert missing.status_code == 404

    replay = build_session_replay_payload(
        {
            "session_id": "sess-api-rec",
            "candidate_name": "Deniz",
            "role_title": "Backend",
            "messages": [
                {"role": "interviewer", "content": "Cache mimarinizi anlatir misiniz?"},
                {"role": "candidate", "content": "Redis ile p95 gecikmeyi %40 dusurdum."},
            ],
            "candidate_profile": {},
        }
    )
    assert replay["turns"][0]["recording_url"] == "/api/v1/interviews/sess-api-rec/turns/1/recording"
