"""Tur bazlı ses/video kayıtları için yerel disk ve opsiyonel S3/MinIO depolama soyutlaması (T-12)."""

from __future__ import annotations

import json
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from config import settings

_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,80}$")

_MIME_EXTENSIONS = {
    "audio/webm": ".webm",
    "audio/ogg": ".ogg",
    "audio/mpeg": ".mp3",
    "audio/mp3": ".mp3",
    "audio/wav": ".wav",
    "audio/x-wav": ".wav",
    "audio/mp4": ".m4a",
    "video/webm": ".webm",
}


def _sanitize_session_id(session_id: str) -> str:
    clean = (session_id or "").strip()
    if not _SAFE_ID_RE.match(clean):
        raise ValueError("Geçersiz oturum kimliği.")
    return clean


def _normalize_mime(content_type: Optional[str]) -> Tuple[str, str]:
    raw = (content_type or "audio/webm").split(";", 1)[0].strip().lower()
    if raw not in _MIME_EXTENSIONS:
        raise ValueError("Desteklenmeyen kayıt medya tipi.")
    return raw, _MIME_EXTENSIONS[raw]


class RecordingStorageService:
    """Yerel (`./storage/recordings`) ve opsiyonel S3/MinIO istemci soyutlaması."""

    def __init__(self, base_dir: Optional[Path] = None, s3_client: Any = None) -> None:
        self._base_dir = base_dir
        self._s3_client = s3_client

    @property
    def base_dir(self) -> Path:
        if self._base_dir is not None:
            return self._base_dir
        return Path(settings.RECORDINGS_DIR)

    def _use_s3(self) -> bool:
        return (
            self._s3_client is not None
            or (
                (settings.STORAGE_BACKEND or "local").strip().lower() == "s3"
                and bool(settings.S3_BUCKET.strip())
            )
        )

    def _get_s3(self) -> Any:
        if self._s3_client is not None:
            return self._s3_client
        import boto3  # type: ignore[import-not-found]

        return boto3.client(
            "s3",
            endpoint_url=settings.S3_ENDPOINT_URL or None,
            aws_access_key_id=settings.S3_ACCESS_KEY_ID or None,
            aws_secret_access_key=settings.S3_SECRET_ACCESS_KEY or None,
        )

    def _object_key(self, session_id: str, turn_index: int, ext: str) -> str:
        return f"recordings/{session_id}/turn_{turn_index}{ext}"

    def save_turn_recording(
        self,
        session_id: str,
        turn_index: int,
        data: bytes,
        content_type: Optional[str] = "audio/webm",
        started_at_ms: Optional[int] = None,
        duration_ms: Optional[int] = None,
    ) -> Dict[str, Any]:
        sid = _sanitize_session_id(session_id)
        if turn_index < 1 or turn_index > 500:
            raise ValueError("Geçersiz tur indeksi.")
        if not data:
            raise ValueError("Boş kayıt dosyası yüklenemez.")
        max_bytes = max(1, int(settings.MAX_RECORDING_SIZE_MB)) * 1024 * 1024
        if len(data) > max_bytes:
            raise ValueError(f"Kayıt boyutu en fazla {settings.MAX_RECORDING_SIZE_MB} MB olabilir.")
        mime, ext = _normalize_mime(content_type)

        meta = {
            "session_id": sid,
            "turn_index": turn_index,
            "content_type": mime,
            "extension": ext,
            "size_bytes": len(data),
            "started_at_ms": started_at_ms,
            "duration_ms": duration_ms,
            "backend": "s3" if self._use_s3() else "local",
            "recording_url": f"/api/v1/interviews/{sid}/turns/{turn_index}/recording",
            "uploaded_at": datetime.now(timezone.utc).isoformat(),
        }

        if self._use_s3():
            s3 = self._get_s3()
            bucket = settings.S3_BUCKET or "interview-recordings"
            key = self._object_key(sid, turn_index, ext)
            meta_key = f"recordings/{sid}/turn_{turn_index}.json"
            s3.put_object(Bucket=bucket, Key=key, Body=data, ContentType=mime)
            s3.put_object(
                Bucket=bucket,
                Key=meta_key,
                Body=json.dumps({**meta, "key": key}).encode("utf-8"),
                ContentType="application/json",
            )
            return meta

        sess_dir = self.base_dir / sid
        sess_dir.mkdir(parents=True, exist_ok=True)
        for old in sess_dir.glob(f"turn_{turn_index}.*"):
            old.unlink(missing_ok=True)
        media_path = sess_dir / f"turn_{turn_index}{ext}"
        meta_path = sess_dir / f"turn_{turn_index}.json"
        media_path.write_bytes(data)
        meta_path.write_text(
            json.dumps({**meta, "filename": media_path.name}, ensure_ascii=False),
            encoding="utf-8",
        )
        return meta

    def load_turn_recording(
        self, session_id: str, turn_index: int
    ) -> Optional[Tuple[bytes, Dict[str, Any]]]:
        sid = _sanitize_session_id(session_id)
        if turn_index < 1 or turn_index > 500:
            return None

        if self._use_s3():
            s3 = self._get_s3()
            bucket = settings.S3_BUCKET or "interview-recordings"
            meta_key = f"recordings/{sid}/turn_{turn_index}.json"
            try:
                meta_obj = s3.get_object(Bucket=bucket, Key=meta_key)
                meta = json.loads(meta_obj["Body"].read().decode("utf-8"))
                media_obj = s3.get_object(Bucket=bucket, Key=meta["key"])
                return media_obj["Body"].read(), meta
            except Exception:
                return None

        meta_path = self.base_dir / sid / f"turn_{turn_index}.json"
        if not meta_path.is_file():
            return None
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        media_path = self.base_dir / sid / str(meta.get("filename") or f"turn_{turn_index}.webm")
        if not media_path.is_file():
            return None
        return media_path.read_bytes(), meta

    def list_turn_recordings(self, session_id: str) -> Dict[int, Dict[str, Any]]:
        try:
            sid = _sanitize_session_id(session_id)
        except ValueError:
            return {}
        if self._use_s3():
            return {}
        sess_dir = self.base_dir / sid
        if not sess_dir.is_dir():
            return {}
        found: Dict[int, Dict[str, Any]] = {}
        for meta_path in sorted(sess_dir.glob("turn_*.json")):
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
                idx = int(meta["turn_index"])
                found[idx] = meta
            except Exception:
                continue
        return found

    def delete_session_recordings(self, session_id: str) -> List[str]:
        try:
            sid = _sanitize_session_id(session_id)
        except ValueError:
            return []
        deleted: List[str] = []
        sess_dir = self.base_dir / sid
        if sess_dir.is_dir():
            deleted = [p.name for p in sess_dir.iterdir()]
            shutil.rmtree(sess_dir, ignore_errors=True)
        return deleted


storage_service = RecordingStorageService()
