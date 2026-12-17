import asyncio
import base64
from dataclasses import dataclass, field
import json
import logging
import re
from typing import Any, AsyncGenerator, Dict, List, Optional, Tuple
import httpx
from config import settings

logger = logging.getLogger(__name__)

_TURKISH_VOWELS = set("aeıioöuüAEIİOÖUÜ")

# ElevenLabs çok dilli (eleven_turbo_v2_5 — Türkçe destekli) hazır ses kataloğu
ELEVENLABS_VOICE_PRESETS: List[Dict[str, str]] = [
    {
        "voice_id": "EXAVITQu4vr4xnSDxMaL",
        "name": "Sarah",
        "gender": "female",
        "style": "Doğal, profesyonel",
        "language": "multilingual (TR)",
    },
    {
        "voice_id": "cgSgspJ2msm6clMCkdW9",
        "name": "Jessica",
        "gender": "female",
        "style": "Canlı, anlaşılır",
        "language": "multilingual (TR)",
    },
    {
        "voice_id": "Xb7hH8MSUJpSbSDYk0k2",
        "name": "Alice",
        "gender": "female",
        "style": "Net, kurumsal",
        "language": "multilingual (TR)",
    },
    {
        "voice_id": "JBFqnCBsd6RMkjVDRZzb",
        "name": "George",
        "gender": "male",
        "style": "Otoriter, tok",
        "language": "multilingual (TR)",
    },
    {
        "voice_id": "nPczCjzI2devNBz1zQrb",
        "name": "Brian",
        "gender": "male",
        "style": "Sakin, derin",
        "language": "multilingual (TR)",
    },
    {
        "voice_id": "iP95p4xoKVk53GoZ742B",
        "name": "Chris",
        "gender": "male",
        "style": "Doğal, konuşkan",
        "language": "multilingual (TR)",
    },
]

_VOICE_PRESET_BY_ID: Dict[str, Dict[str, str]] = {
    v["voice_id"]: v for v in ELEVENLABS_VOICE_PRESETS
}

_FEMALE_AVATAR_TOKENS = {
    "ann", "anna", "judy", "june", "elenora", "eleanor", "katya", "kate", "katie",
    "sarah", "sara", "alice", "jessica", "emma", "olivia", "sophia", "sofia",
    "mia", "claire", "elena", "maria", "lisa", "laura", "hannah", "rachel",
    "chloe", "lily", "zoe", "emily", "victoria", "natalie", "monica", "angela",
    "rebecca", "samantha", "diana", "eva", "nina", "maya", "kristin", "susan",
    "helen", "karen", "nancy", "linda", "marianne", "megan", "amanda", "stephanie",
    "ashley", "nicole", "melissa", "lauren", "kayla", "danielle", "abigail",
    "grace", "charlotte", "amelia", "evelyn", "ava", "isabella", "clara", "julia",
    "leah", "lucy", "lydia", "naomi", "nora", "ruby", "stella", "ayse", "zeynep",
    "elif", "selin", "female", "woman", "lady", "kadın", "kadin",
}

_MALE_AVATAR_TOKENS = {
    "bryan", "brian", "dexter", "shawn", "sean", "silas", "wayne", "josh",
    "joshua", "eric", "edward", "tyler", "daniel", "david", "michael", "james",
    "john", "robert", "william", "richard", "thomas", "charles", "chris",
    "christopher", "matthew", "anthony", "mark", "donald", "steven", "paul",
    "andrew", "kenneth", "george", "kevin", "ronald", "timothy", "jason",
    "jeffrey", "ryan", "jacob", "gary", "nicholas", "jonathan", "stephen",
    "justin", "scott", "brandon", "benjamin", "samuel", "gregory", "frank",
    "alexander", "patrick", "raymond", "jack", "dennis", "aaron", "adam",
    "henry", "peter", "nathan", "zachary", "kyle", "walter", "jeremy", "ethan",
    "carl", "keith", "roger", "christian", "austin", "arthur", "jesse", "dylan",
    "bruce", "gabriel", "logan", "alan", "vincent", "philip", "liam", "noah",
    "oliver", "lucas", "mason", "leo", "mateo", "male", "man", "guy", "erkek",
}


def infer_avatar_gender(name: str = "", explicit_gender: str = "") -> str:
    """
    LiveAvatar API'sinden gelen `gender` alanından veya avatar adından
    (örn. "Ann Doctor Standing" -> "female", "Bryan Tech Sitting" -> "male")
    karakterin cinsiyetini belirler.
    """
    raw_g = (explicit_gender or "").strip().lower()
    if raw_g in ("female", "f", "woman", "kadın", "kadin"):
        return "female"
    if raw_g in ("male", "m", "man", "erkek"):
        return "male"

    tokens = re.findall(r"[a-zA-ZçğıöşüÇĞİÖŞÜ]+", (name or "").lower())
    for tok in tokens:
        if tok in _FEMALE_AVATAR_TOKENS:
            return "female"
        if tok in _MALE_AVATAR_TOKENS:
            return "male"
    return "unknown"


def get_voice_name(voice_id: str) -> str:
    """Bilinen bir ElevenLabs Voice ID için okunabilir isim döndürür."""
    cleaned = (voice_id or "").strip()
    preset = _VOICE_PRESET_BY_ID.get(cleaned)
    if preset:
        return preset["name"]
    if not cleaned:
        return "Varsayılan"
    return f"Özel ({cleaned[:8]}…)"


def resolve_voice_id_for_avatar(
    avatar_name: str = "",
    avatar_gender: str = "",
    voice_mode: str = "auto",
    explicit_voice_id: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Seçilen avatarın cinsiyetine ve kullanıcının ses moduna göre kullanılacak
    ElevenLabs Voice ID bilgisini döndürür:
    - `voice_mode == "manual"` (veya geçerli `explicit_voice_id` ile manuel seçim):
      doğrudan belirtilen ses kullanılır.
    - `voice_mode == "auto"`:
      kadın avatar -> `ELEVENLABS_FEMALE_VOICE_ID` (Sarah),
      erkek avatar -> `ELEVENLABS_MALE_VOICE_ID` (George),
      belirsiz -> `ELEVENLABS_VOICE_ID`.
    """
    normalized_mode = (voice_mode or "auto").strip().lower()
    if normalized_mode not in ("auto", "manual"):
        normalized_mode = "auto"

    clean_explicit = (explicit_voice_id or "").strip()
    inferred_gender = infer_avatar_gender(name=avatar_name, explicit_gender=avatar_gender)

    if normalized_mode == "manual" and clean_explicit and clean_explicit.lower() not in ("auto", "custom"):
        preset = _VOICE_PRESET_BY_ID.get(clean_explicit)
        return {
            "voice_id": clean_explicit,
            "voice_name": preset["name"] if preset else get_voice_name(clean_explicit),
            "gender": preset["gender"] if preset else inferred_gender,
            "voice_mode": "manual",
            "avatar_gender": inferred_gender,
        }

    if inferred_gender == "female":
        resolved_id = (settings.ELEVENLABS_FEMALE_VOICE_ID or "EXAVITQu4vr4xnSDxMaL").strip()
    elif inferred_gender == "male":
        resolved_id = (settings.ELEVENLABS_MALE_VOICE_ID or settings.ELEVENLABS_VOICE_ID or "JBFqnCBsd6RMkjVDRZzb").strip()
    else:
        resolved_id = (settings.ELEVENLABS_VOICE_ID or "JBFqnCBsd6RMkjVDRZzb").strip()

    preset = _VOICE_PRESET_BY_ID.get(resolved_id)
    return {
        "voice_id": resolved_id,
        "voice_name": preset["name"] if preset else get_voice_name(resolved_id),
        "gender": preset["gender"] if preset else inferred_gender,
        "voice_mode": "auto",
        "avatar_gender": inferred_gender,
    }


def get_voice_catalog() -> Dict[str, Any]:
    """Arayüz ses seçici için tüm ElevenLabs ön tanımlı ses kataloğunu döndürür."""
    female_default = (settings.ELEVENLABS_FEMALE_VOICE_ID or "EXAVITQu4vr4xnSDxMaL").strip()
    male_default = (settings.ELEVENLABS_MALE_VOICE_ID or settings.ELEVENLABS_VOICE_ID or "JBFqnCBsd6RMkjVDRZzb").strip()
    return {
        "provider": settings.TTS_PROVIDER,
        "model_id": settings.ELEVENLABS_MODEL_ID,
        "configured": settings.has_elevenlabs_key,
        "default_voice_id": settings.ELEVENLABS_VOICE_ID,
        "default_female_voice_id": female_default,
        "default_male_voice_id": male_default,
        "voices": list(ELEVENLABS_VOICE_PRESETS),
    }

# Türkçe STT çıktılarında sık bozulan teknik yazılım/AI terimlerinin normalizasyon sözlüğü
_TECH_TRANSCRIPT_REPLACEMENTS: List[Tuple[re.Pattern[str], str]] = [
    (re.compile(r"\bfast\s*api\b", re.IGNORECASE), "FastAPI"),
    (re.compile(r"\bpg\s*vektör\b|\bpg\s*vector\b|\bp\s*g\s*vector\b", re.IGNORECASE), "pgvector"),
    (re.compile(r"\blang\s*graph\b|\bleng\s*graf\b", re.IGNORECASE), "LangGraph"),
    (re.compile(r"\blang\s*chain\b", re.IGNORECASE), "LangChain"),
    (re.compile(r"\bweb\s*rtc\b|\bweb\s*r\s*t\s*c\b", re.IGNORECASE), "WebRTC"),
    (re.compile(r"\bweb\s*socket\b|\bveb\s*soket\b", re.IGNORECASE), "WebSocket"),
    (re.compile(r"\bpostgre\s*sql\b|\bpostgres\s*q\s*l\b|\bpost\s*gres\b", re.IGNORECASE), "PostgreSQL"),
    (re.compile(r"\bkübernetis\b|\bkubernetis\b|\bkuber\s*netes\b", re.IGNORECASE), "Kubernetes"),
    (re.compile(r"\brabbit\s*m\s*q\b|\brabit\s*m\s*q\b", re.IGNORECASE), "RabbitMQ"),
    (re.compile(r"\beleven\s*labs\b", re.IGNORECASE), "ElevenLabs"),
    (re.compile(r"\bhey\s*gen\b", re.IGNORECASE), "HeyGen"),
    (re.compile(r"\basync\s*i\s*o\b|\basenkron\s*io\b", re.IGNORECASE), "Asyncio"),
    (re.compile(r"\bsql\s*alchemy\b", re.IGNORECASE), "SQLAlchemy"),
    (re.compile(r"\bopen\s*ai\b", re.IGNORECASE), "OpenAI"),
    (re.compile(r"\bdeep\s*gram\b", re.IGNORECASE), "Deepgram"),
    (re.compile(r"\bdokır\b|\bdocker\b", re.IGNORECASE), "Docker"),
    (re.compile(r"\bredis\b", re.IGNORECASE), "Redis"),
    (re.compile(r"\bkafka\b", re.IGNORECASE), "Kafka"),
    (re.compile(r"\bmikro\s+servis\b", re.IGNORECASE), "mikroservis"),
    (re.compile(r"\bpayton\b|\bpiton\b", re.IGNORECASE), "Python"),
]


def normalize_technical_transcript(text: str) -> str:
    """
    Tarayıcı veya sunucu STT çıktılarında Türkçe fonetik nedeniyle bozulan
    yazılım ve yapay zeka terimlerini (FastAPI, pgvector, LangGraph, Kubernetes vb.)
    doğru teknik yazımına normalize eder.
    """
    cleaned = (text or "").strip()
    if not cleaned:
        return ""
    result = cleaned
    for pattern, canonical in _TECH_TRANSCRIPT_REPLACEMENTS:
        result = pattern.sub(canonical, result)
    return re.sub(r"\s{2,}", " ", result).strip()


@dataclass
class TTSStreamChunk:
    """
    Ses (audio), metin hizalama (word_timings) ve avatar senkronizasyonu için
    birleşik TTS akış paketi.
    """

    audio_bytes: bytes
    mime_type: str = "audio/mpeg"
    chunk_index: int = 0
    is_mock: bool = False
    sync_source: str = "elevenlabs_alignment"  # "elevenlabs_alignment" | "elevenlabs_stream" | "mock_tts"
    word_timings: List[Dict[str, Any]] = field(default_factory=list)
    spoken_progress: str = ""
    chunk_duration_ms: Optional[int] = None


def compute_word_weights(text: str) -> List[Dict[str, Any]]:
    """
    Metindeki her kelime için Türkçe hece/sesli harf sayısı ve noktalama duraklamalarına
    göre ağırlıklı süre oranları (start_ratio, end_ratio) ve tahmini milisaniye hesabı üretir.
    ElevenLabs alignment zaman damgalarının olmadığı fallback durumlarında (raw stream veya
    tarayıcı TTS) yazı-ses-avatar senkronizasyon eğrisi olarak kullanılır.
    """
    words = (text or "").split()
    if not words:
        return []

    raw_weights: List[float] = []
    for word in words:
        # Hece/ünlü harf sayısı + gövde uzunluğu
        vowel_count = sum(1 for ch in word if ch in _TURKISH_VOWELS)
        alnum_count = sum(1 for ch in word if ch.isalnum())
        base = max(1.0, vowel_count * 1.15 + alnum_count * 0.22)

        # Noktalama işaretlerinin doğal nefes/duraklama payı
        pause = 0.0
        stripped = word.rstrip("\"'”’)]")
        if stripped.endswith((".", "!", "?", "...")):
            pause = 2.1
        elif stripped.endswith((",", ";", ":")):
            pause = 1.15
        elif stripped.endswith(("—", "-")):
            pause = 0.65

        raw_weights.append(base + pause)

    total_weight = sum(raw_weights) or 1.0
    # Türkçe doğal konuşma hızı (~14.2 karakter/sn, noktalama dahil ortalama ~260ms/birim)
    est_total_ms = max(900, int(round(total_weight * 125.0)))

    result: List[Dict[str, Any]] = []
    cumulative = 0.0
    for idx, (word, weight) in enumerate(zip(words, raw_weights)):
        start_ratio = cumulative / total_weight
        cumulative += weight
        end_ratio = min(1.0, cumulative / total_weight)
        if idx == len(words) - 1:
            end_ratio = 1.0
        result.append(
            {
                "index": idx,
                "word": word,
                "weight": round(weight / total_weight, 6),
                "start_ratio": round(start_ratio, 6),
                "end_ratio": round(end_ratio, 6),
                "estimated_start_ms": int(round(start_ratio * est_total_ms)),
                "estimated_end_ms": int(round(end_ratio * est_total_ms)),
            }
        )
    return result


class WordAlignmentAssembler:
    """
    ElevenLabs `/stream/with-timestamps` uç noktasından akan karakter bazlı
    `alignment` dizilerini parça sınırları (chunk boundary) boyunca birleştirip
    milisaniye hassasiyetinde kelime zaman çizelgesine (`word_timings`) dönüştürür.
    """

    def __init__(self) -> None:
        self._current_chars: List[str] = []
        self._current_start_ms: Optional[int] = None
        self._current_end_ms: int = 0
        self._word_index: int = 0
        self._time_offset_sec: float = 0.0
        self._last_raw_end_sec: float = 0.0
        self._last_abs_end_sec: float = 0.0
        self.all_word_timings: List[Dict[str, Any]] = []

    @property
    def total_duration_ms(self) -> int:
        if self.all_word_timings:
            return max(
                int(round(self._last_abs_end_sec * 1000)),
                self.all_word_timings[-1]["end_ms"],
            )
        return int(round(self._last_abs_end_sec * 1000))

    @property
    def spoken_text_so_far(self) -> str:
        return " ".join(item["word"] for item in self.all_word_timings)

    def feed_alignment(self, alignment: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
        if not alignment:
            return []

        chars = alignment.get("characters") or []
        starts = alignment.get("character_start_times_seconds") or []
        ends = alignment.get("character_end_times_seconds") or []
        count = min(len(chars), len(starts), len(ends))
        if count == 0:
            return []

        first_start = float(starts[0])
        # Eğer API yeni chunk'ta zamanı 0'dan başlattıysa kümülatif ofset ekle
        if self._last_raw_end_sec > 0.05 and first_start < (self._last_raw_end_sec - 0.05):
            self._time_offset_sec = self._last_abs_end_sec

        newly_completed: List[Dict[str, Any]] = []
        for i in range(count):
            ch = str(chars[i])
            raw_s = max(0.0, float(starts[i]))
            raw_e = max(raw_s, float(ends[i]))
            abs_s = raw_s + self._time_offset_sec
            abs_e = max(abs_s, raw_e + self._time_offset_sec)

            self._last_raw_end_sec = max(self._last_raw_end_sec, raw_e)
            self._last_abs_end_sec = max(self._last_abs_end_sec, abs_e)

            s_ms = int(round(abs_s * 1000))
            e_ms = int(round(abs_e * 1000))

            if ch.isspace():
                if self._current_chars:
                    word_item = self._commit_current_word()
                    newly_completed.append(word_item)
            else:
                if self._current_start_ms is None:
                    self._current_start_ms = s_ms
                self._current_chars.append(ch)
                self._current_end_ms = max(self._current_end_ms, e_ms)

        return newly_completed

    def flush(self) -> List[Dict[str, Any]]:
        """Akış bittiğinde tamponda kalan son kelimeyi zaman çizelgesine ekler."""
        if not self._current_chars:
            return []
        return [self._commit_current_word()]

    def _commit_current_word(self) -> Dict[str, Any]:
        word_text = "".join(self._current_chars)
        start_ms = self._current_start_ms if self._current_start_ms is not None else 0
        end_ms = max(start_ms + 40, self._current_end_ms)
        if self.all_word_timings and start_ms < self.all_word_timings[-1]["start_ms"]:
            start_ms = self.all_word_timings[-1]["end_ms"]
            end_ms = max(start_ms + 40, end_ms)

        item = {
            "index": self._word_index,
            "word": word_text,
            "start_ms": start_ms,
            "end_ms": end_ms,
        }
        self._word_index += 1
        self._current_chars = []
        self._current_start_ms = None
        self._current_end_ms = end_ms
        self.all_word_timings.append(item)
        return item


class ExternalMediaService:
    """
    Deepgram Nova-2 & OpenAI Whisper (STT), ElevenLabs (TTS ses sentezi) ve
    HeyGen (gerçek zamanlı video/avatar akışı) harici API'leri ile
    httpx.AsyncClient üzerinden haberleşen asenkron ve söz kesilebilir (interruptible)
    medya servisi.
    Anahtarlar boş olduğunda veya harici API hata döndürdüğünde kesinlikle çökmez;
    otomatik olarak mock/fallback akışına geçer.
    Yerel model eğitimi veya XTTSv2/RVC içermez.
    """

    def __init__(self) -> None:
        self._client: Optional[httpx.AsyncClient] = None

    async def get_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(30.0, connect=10.0)
            )
        return self._client

    async def close(self) -> None:
        """Paylaşılan httpx.AsyncClient bağlantısını kapatır."""
        if self._client is not None and not self._client.is_closed:
            await self._client.aclose()
            self._client = None

    # =========================================================================
    # STT (Speech-to-Text): Deepgram Nova-2 & OpenAI Whisper & Mock Fallback
    # =========================================================================

    async def _transcribe_with_deepgram(
        self,
        audio_bytes: bytes,
        mime_type: str = "audio/webm",
        language: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """Deepgram Nova-2 `/listen` REST API üzerinden asenkron STT dönüşümü yapar."""
        if not settings.has_deepgram_key or not audio_bytes:
            return None

        lang = (language or settings.DEEPGRAM_LANGUAGE or "tr").strip()
        base_url = settings.DEEPGRAM_BASE_URL.rstrip("/")
        url = (
            f"{base_url}/listen"
            f"?model={settings.DEEPGRAM_MODEL}"
            f"&language={lang}"
            f"&smart_format=true&punctuate=true"
        )
        headers = {
            "Authorization": f"Token {settings.DEEPGRAM_API_KEY}",
            "Content-Type": mime_type or "audio/webm",
        }

        client = await self.get_client()
        try:
            response = await client.post(url, headers=headers, content=audio_bytes)
            response.raise_for_status()
            data = response.json()
            channels = data.get("results", {}).get("channels", [])
            if channels:
                alternatives = channels[0].get("alternatives", [])
                if alternatives:
                    transcript = (alternatives[0].get("transcript") or "").strip()
                    confidence = float(alternatives[0].get("confidence") or 0.0)
                    return {
                        "text": transcript,
                        "confidence": round(confidence, 4),
                        "provider": "deepgram",
                        "model": settings.DEEPGRAM_MODEL,
                        "language": lang,
                        "is_mock": False,
                    }
        except asyncio.CancelledError:
            logger.info("Deepgram STT isteği iptal edildi (CancelledError).")
            raise
        except Exception as exc:
            logger.warning(
                "Deepgram Nova-2 STT çağrısı başarısız oldu, fallback STT'ye geçiliyor: %s",
                exc,
            )
        return None

    async def _transcribe_with_whisper(
        self,
        audio_bytes: bytes,
        mime_type: str = "audio/webm",
        language: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """OpenAI Whisper `/audio/transcriptions` REST API üzerinden asenkron STT dönüşümü yapar."""
        if not settings.has_openai_key or not audio_bytes:
            return None

        lang = (language or settings.STT_LANGUAGE or "tr").strip()
        ext = "webm"
        if "wav" in (mime_type or "").lower():
            ext = "wav"
        elif "mp3" in (mime_type or "").lower() or "mpeg" in (mime_type or "").lower():
            ext = "mp3"
        elif "ogg" in (mime_type or "").lower():
            ext = "ogg"
        elif "mp4" in (mime_type or "").lower() or "m4a" in (mime_type or "").lower():
            ext = "m4a"

        url = f"{settings.OPENAI_BASE_URL.rstrip('/')}/audio/transcriptions"
        headers = {
            "Authorization": f"Bearer {settings.OPENAI_API_KEY}",
        }
        files = {
            "file": (f"speech.{ext}", audio_bytes, mime_type or "audio/webm"),
        }
        form_data = {
            "model": settings.OPENAI_WHISPER_MODEL,
            "language": lang,
        }

        client = await self.get_client()
        try:
            response = await client.post(
                url, headers=headers, data=form_data, files=files
            )
            response.raise_for_status()
            data = response.json()
            transcript = (data.get("text") or "").strip()
            return {
                "text": transcript,
                "confidence": 1.0 if transcript else 0.0,
                "provider": "openai_whisper",
                "model": settings.OPENAI_WHISPER_MODEL,
                "language": lang,
                "is_mock": False,
            }
        except asyncio.CancelledError:
            logger.info("OpenAI Whisper STT isteği iptal edildi (CancelledError).")
            raise
        except Exception as exc:
            logger.warning(
                "OpenAI Whisper STT çağrısı başarısız oldu, fallback STT'ye geçiliyor: %s",
                exc,
            )
        return None

    async def transcribe_audio_stt(
        self,
        audio_bytes: bytes,
        mime_type: str = "audio/webm",
        language: Optional[str] = None,
        fallback_transcript: Optional[str] = None,
        cancel_event: Optional[asyncio.Event] = None,
    ) -> Dict[str, Any]:
        """
        Gelen ses baytlarını yapılandırılan STT sağlayıcısı (Deepgram Nova-2 veya OpenAI Whisper)
        ile metne dönüştürür.
        Anahtarlar boşsa veya harici API hata verirse kesinlikle exception fırlatmaz;
        güvenli mock/fallback sonucu döndürür.
        """
        if cancel_event and cancel_event.is_set():
            return {
                "text": (fallback_transcript or "").strip(),
                "confidence": 0.0,
                "provider": "cancelled",
                "is_mock": True,
            }

        provider = (settings.STT_PROVIDER or "deepgram").lower().strip()
        lang = (language or settings.STT_LANGUAGE or "tr").strip()

        if provider != "mock" and audio_bytes:
            # 1. Öncelik: Deepgram Nova-2
            if provider == "deepgram" and settings.has_deepgram_key:
                res = await self._transcribe_with_deepgram(
                    audio_bytes=audio_bytes,
                    mime_type=mime_type,
                    language=lang,
                )
                if res is not None:
                    res["text"] = normalize_technical_transcript(res.get("text", ""))
                    return res
                # Deepgram hata verdiyse ve OpenAI anahtarı varsa Whisper yedek olarak denenir
                if settings.has_openai_key:
                    whisper_res = await self._transcribe_with_whisper(
                        audio_bytes=audio_bytes,
                        mime_type=mime_type,
                        language=lang,
                    )
                    if whisper_res is not None:
                        whisper_res["text"] = normalize_technical_transcript(
                            whisper_res.get("text", "")
                        )
                        return whisper_res

            # 2. Öncelik: OpenAI Whisper (provider=="whisper" veya Deepgram anahtarı olmayıp OpenAI anahtarı varsa)
            elif (provider == "whisper" and settings.has_openai_key) or (
                not settings.has_deepgram_key and settings.has_openai_key
            ):
                whisper_res = await self._transcribe_with_whisper(
                    audio_bytes=audio_bytes,
                    mime_type=mime_type,
                    language=lang,
                )
                if whisper_res is not None:
                    whisper_res["text"] = normalize_technical_transcript(
                        whisper_res.get("text", "")
                    )
                    return whisper_res
                if settings.has_deepgram_key:
                    dg_res = await self._transcribe_with_deepgram(
                        audio_bytes=audio_bytes,
                        mime_type=mime_type,
                        language=lang,
                    )
                    if dg_res is not None:
                        dg_res["text"] = normalize_technical_transcript(
                            dg_res.get("text", "")
                        )
                        return dg_res

        # 3. Güvenli Mock / Fallback STT
        clean_fallback = normalize_technical_transcript(fallback_transcript or "")
        return {
            "text": clean_fallback,
            "confidence": 1.0 if clean_fallback else 0.0,
            "provider": "mock_fallback",
            "model": "mock-stt-v1",
            "language": lang,
            "bytes_processed": len(audio_bytes) if audio_bytes else 0,
            "is_mock": True,
        }

    @staticmethod
    def normalize_technical_transcript(text: str) -> str:
        return normalize_technical_transcript(text)

    # =========================================================================
    # TTS (Text-to-Speech): ElevenLabs Streaming (Timestamps + Raw) & Mock Fallback
    # =========================================================================

    @staticmethod
    def compute_word_weights(text: str) -> List[Dict[str, Any]]:
        """Dış modüllerin erişimi için ağırlıklı kelime zamanlama yardımcısı."""
        return compute_word_weights(text)

    async def _stream_mock_tts(
        self,
        text: str,
        cancel_event: Optional[asyncio.Event] = None,
    ) -> AsyncGenerator[bytes, None]:
        """
        ElevenLabs API anahtarı boş olduğunda veya API hatası oluştuğunda devreye giren
        söz kesilebilir (interruptible) kelime bazlı sahte (mock) TTS ses akışı.
        """
        words = (text or "").split()
        for word in words:
            if cancel_event and cancel_event.is_set():
                logger.info("ElevenLabs simülasyon TTS akışı interrupt ile durduruldu.")
                break
            await asyncio.sleep(0.06)
            yield f"AUDIO_PCM:{word}".encode("utf-8")

    async def _stream_mock_tts_with_sync(
        self,
        text: str,
        cancel_event: Optional[asyncio.Event] = None,
    ) -> AsyncGenerator[TTSStreamChunk, None]:
        """
        Mock TTS akışını tahmini ağırlıklı kelime zamanlamalarıyla (`TTSStreamChunk`) üretir.
        """
        weights = compute_word_weights(text)
        spoken_words: List[str] = []
        for idx, item in enumerate(weights):
            if cancel_event and cancel_event.is_set():
                logger.info("Mock senkron TTS akışı interrupt ile durduruldu.")
                break
            await asyncio.sleep(0.06)
            word = item["word"]
            spoken_words.append(word)
            timing = {
                "index": idx,
                "word": word,
                "start_ms": item["estimated_start_ms"],
                "end_ms": item["estimated_end_ms"],
            }
            yield TTSStreamChunk(
                audio_bytes=f"AUDIO_PCM:{word}".encode("utf-8"),
                mime_type="audio/x-mock-pcm",
                chunk_index=idx,
                is_mock=True,
                sync_source="mock_tts",
                word_timings=[timing],
                spoken_progress=" ".join(spoken_words),
                chunk_duration_ms=max(40, timing["end_ms"] - timing["start_ms"]),
            )

    async def _stream_elevenlabs_with_timestamps(
        self,
        text: str,
        resolved_voice_id: str,
        cancel_event: Optional[asyncio.Event] = None,
        output_format: str = "mp3_44100_128",
        language: Optional[str] = None,
    ) -> AsyncGenerator[TTSStreamChunk, None]:
        """
        ElevenLabs `/stream/with-timestamps` NDJSON akışını kullanarak gerçek ses
        paketlerini (MP3 veya LiveAvatar LITE için PCM 24kHz) milisaniye hassasiyetinde
        kelime zaman damgalarıyla (`word_timings`) eşzamanlı olarak üretir.
        """
        resolved_fmt = (output_format or "mp3_44100_128").strip()
        resolved_mime = (
            "audio/pcm;rate=24000" if resolved_fmt.startswith("pcm_24000") else (
                "audio/pcm" if resolved_fmt.startswith("pcm_") else "audio/mpeg"
            )
        )
        url = (
            f"{settings.ELEVENLABS_BASE_URL.rstrip('/')}"
            f"/text-to-speech/{resolved_voice_id}/stream/with-timestamps"
            f"?output_format={resolved_fmt}"
        )
        headers = {
            "xi-api-key": settings.ELEVENLABS_API_KEY,
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        payload = {
            "text": text,
            "model_id": settings.ELEVENLABS_MODEL_ID,
            **({"language_code": language} if language in ("tr", "en") else {}),
            "voice_settings": {
                "stability": 0.5,
                "similarity_boost": 0.75,
            },
        }

        client = await self.get_client()
        assembler = WordAlignmentAssembler()
        chunk_idx = 0

        async with client.stream(
            "POST", url, headers=headers, json=payload
        ) as response:
            response.raise_for_status()
            async for raw_line in response.aiter_lines():
                if cancel_event and cancel_event.is_set():
                    logger.info("ElevenLabs timestamped TTS akışı kullanıcı tarafından kesildi.")
                    return

                line = (raw_line or "").strip()
                if not line:
                    continue

                try:
                    frame = json.loads(line)
                except json.JSONDecodeError:
                    logger.debug("ElevenLabs timestamped akışında JSON dışı satır atlandı.")
                    continue

                alignment = frame.get("alignment") or frame.get("normalized_alignment")
                new_timings = assembler.feed_alignment(alignment)

                audio_b64 = frame.get("audio_base64") or ""
                audio_bytes = b""
                if audio_b64:
                    try:
                        audio_bytes = base64.b64decode(audio_b64)
                    except Exception as dec_exc:
                        logger.warning("ElevenLabs audio_base64 çözme uyarısı: %s", dec_exc)
                        audio_bytes = b""

                if audio_bytes or new_timings:
                    chunk_dur = None
                    if new_timings:
                        chunk_dur = max(0, new_timings[-1]["end_ms"] - new_timings[0]["start_ms"])
                    yield TTSStreamChunk(
                        audio_bytes=audio_bytes,
                        mime_type=resolved_mime,
                        chunk_index=chunk_idx,
                        is_mock=False,
                        sync_source="elevenlabs_alignment",
                        word_timings=new_timings,
                        spoken_progress=assembler.spoken_text_so_far,
                        chunk_duration_ms=chunk_dur,
                    )
                    chunk_idx += 1

        if not (cancel_event and cancel_event.is_set()):
            tail_timings = assembler.flush()
            if tail_timings:
                yield TTSStreamChunk(
                    audio_bytes=b"",
                    mime_type=resolved_mime,
                    chunk_index=chunk_idx,
                    is_mock=False,
                    sync_source="elevenlabs_alignment",
                    word_timings=tail_timings,
                    spoken_progress=assembler.spoken_text_so_far,
                    chunk_duration_ms=max(0, tail_timings[-1]["end_ms"] - tail_timings[0]["start_ms"]),
                )

    async def _stream_elevenlabs_raw_mp3(
        self,
        text: str,
        resolved_voice_id: str,
        cancel_event: Optional[asyncio.Event] = None,
        language: Optional[str] = None,
    ) -> AsyncGenerator[TTSStreamChunk, None]:
        """
        ElevenLabs `/stream` ham MP3 uç noktası (timestamped uç nokta desteklenmezse
        otomatik ikincil yedek olarak çalışır).
        """
        url = (
            f"{settings.ELEVENLABS_BASE_URL.rstrip('/')}"
            f"/text-to-speech/{resolved_voice_id}/stream"
            f"?output_format=mp3_44100_128"
        )
        headers = {
            "xi-api-key": settings.ELEVENLABS_API_KEY,
            "Content-Type": "application/json",
            "Accept": "audio/mpeg",
        }
        payload = {
            "text": text,
            "model_id": settings.ELEVENLABS_MODEL_ID,
            **({"language_code": language} if language in ("tr", "en") else {}),
            "voice_settings": {
                "stability": 0.5,
                "similarity_boost": 0.75,
            },
        }

        client = await self.get_client()
        buffer = bytearray()
        chunk_idx = 0
        words = (text or "").split()

        async with client.stream(
            "POST", url, headers=headers, json=payload
        ) as response:
            response.raise_for_status()
            async for raw_chunk in response.aiter_bytes(chunk_size=16384):
                if cancel_event and cancel_event.is_set():
                    logger.info("ElevenLabs raw HTTP TTS akışı kullanıcı tarafından kesildi.")
                    return
                if raw_chunk:
                    buffer.extend(raw_chunk)
                    if len(buffer) >= 16384:
                        approx_word_end = min(len(words), chunk_idx + 1)
                        yield TTSStreamChunk(
                            audio_bytes=bytes(buffer),
                            mime_type="audio/mpeg",
                            chunk_index=chunk_idx,
                            is_mock=False,
                            sync_source="elevenlabs_stream",
                            word_timings=[],
                            spoken_progress=" ".join(words[:approx_word_end]),
                        )
                        buffer.clear()
                        chunk_idx += 1
            if buffer and not (cancel_event and cancel_event.is_set()):
                yield TTSStreamChunk(
                    audio_bytes=bytes(buffer),
                    mime_type="audio/mpeg",
                    chunk_index=chunk_idx,
                    is_mock=False,
                    sync_source="elevenlabs_stream",
                    word_timings=[],
                    spoken_progress=" ".join(words),
                )
                buffer.clear()

    async def stream_tts_with_sync(
        self,
        text: str,
        voice_id: Optional[str] = None,
        cancel_event: Optional[asyncio.Event] = None,
        output_format: str = "mp3_44100_128",
        language: Optional[str] = None,
    ) -> AsyncGenerator[TTSStreamChunk, None]:
        """
        Yazı-ses-avatar senkronizasyonu için birincil TTS akış üreticisi:
        1. ElevenLabs `/stream/with-timestamps` (MP3 veya LiveAvatar için PCM 24kHz + kelime zaman damgaları)
        2. Eğer `pcm_24000` hesap planı nedeniyle 400/401/403/422 döndürürse otomatik `mp3_44100_128`
           ile `/stream/with-timestamps` yeniden denenir (istemci Web Audio köprüsü 24kHz PCM'e çevirir).
        3. Uç nokta hatasında ElevenLabs `/stream` (gerçek MP3 + ağırlıklı eğri)
        4. Anahtar yoksa veya ağ/yetki hatası varsa güvenli mock TTS fallback
        """
        resolved_voice_id = voice_id or settings.ELEVENLABS_VOICE_ID
        provider = (settings.TTS_PROVIDER or "elevenlabs").lower().strip()
        requested_fmt = (output_format or "mp3_44100_128").strip()

        if provider == "mock" or not settings.has_elevenlabs_key:
            async for mock_chunk in self._stream_mock_tts_with_sync(
                text=text, cancel_event=cancel_event
            ):
                yield mock_chunk
            return

        yielded_any = False
        try:
            async for synced_chunk in self._stream_elevenlabs_with_timestamps(
                text=text,
                resolved_voice_id=resolved_voice_id,
                language=language,
                cancel_event=cancel_event,
                output_format=requested_fmt,
            ):
                yielded_any = True
                yield synced_chunk
            return
        except asyncio.CancelledError:
            logger.info("ElevenLabs timestamped TTS görevi iptal edildi (CancelledError).")
            raise
        except httpx.HTTPStatusError as exc:
            status_code = exc.response.status_code if exc.response is not None else 0
            logger.warning(
                "ElevenLabs /stream/with-timestamps hatası (fmt=%s, HTTP %s): %s",
                requested_fmt,
                status_code,
                exc,
            )
            # PCM 24kHz hesap planı kısıtı nedeniyle reddedildiyse MP3 + timestamps ile devam et
            if (
                not yielded_any
                and requested_fmt.startswith("pcm_")
                and status_code in (400, 401, 403, 422)
                and not (cancel_event and cancel_event.is_set())
            ):
                logger.info(
                    "ElevenLabs pcm_24000 desteklenmedi (HTTP %s); mp3_44100_128 + istemci PCM köprüsüne düşülüyor.",
                    status_code,
                )
                try:
                    async for mp3_chunk in self._stream_elevenlabs_with_timestamps(
                        text=text,
                        resolved_voice_id=resolved_voice_id,
                        language=language,
                        cancel_event=cancel_event,
                        output_format="mp3_44100_128",
                    ):
                        yielded_any = True
                        yield mp3_chunk
                    return
                except asyncio.CancelledError:
                    raise
                except Exception as mp3_exc:
                    logger.warning(
                        "ElevenLabs mp3_44100_128 yedeği başarısız (%s), /stream deneniyor.",
                        mp3_exc,
                    )

            # 400/404/422 gibi uç nokta uyumsuzluğu varsa standart /stream ucunu dene
            if not yielded_any and status_code in (400, 403, 404, 405, 422) and not (
                cancel_event and cancel_event.is_set()
            ):
                try:
                    async for raw_chunk in self._stream_elevenlabs_raw_mp3(
                        text=text,
                        resolved_voice_id=resolved_voice_id,
                        language=language,
                        cancel_event=cancel_event,
                    ):
                        yielded_any = True
                        yield raw_chunk
                    return
                except asyncio.CancelledError:
                    raise
                except Exception as raw_exc:
                    logger.warning(
                        "ElevenLabs /stream yedeği de başarısız oldu (%s), mock TTS'e geçiliyor.",
                        raw_exc,
                    )
        except Exception as exc:
            logger.warning(
                "ElevenLabs API hatası (%s), otomatik olarak mock TTS fallback akışına geçiliyor.",
                exc,
            )

        if not yielded_any and not (cancel_event and cancel_event.is_set()):
            async for mock_chunk in self._stream_mock_tts_with_sync(
                text=text, cancel_event=cancel_event
            ):
                yield mock_chunk

    async def stream_elevenlabs_tts(
        self,
        text: str,
        voice_id: Optional[str] = None,
        cancel_event: Optional[asyncio.Event] = None,
    ) -> AsyncGenerator[bytes, None]:
        """
        Geriye dönük uyumluluk için yalnızca ses baytlarını (`bytes`) döndüren sarmalayıcı.
        """
        async for chunk in self.stream_tts_with_sync(
            text=text,
            voice_id=voice_id,
            cancel_event=cancel_event,
        ):
            if chunk.audio_bytes:
                yield chunk.audio_bytes

    # =========================================================================
    # Avatar / Video Stream: HeyGen & Güvenli Mock Fallback
    # =========================================================================

    async def trigger_heygen_avatar_task(
        self,
        session_id: str,
        text: str,
        cancel_event: Optional[asyncio.Event] = None,
    ) -> Dict[str, Any]:
        """
        HeyGen Streaming Avatar API'sine konuşma metnini iletir.
        Kullanıcı araya girdiğinde (`cancel_event`) isteği iptal eder.
        Anahtar boşsa veya API hata döndürürse simulated/fallback yanıt döndürür.
        """
        if cancel_event and cancel_event.is_set():
            return {"status": "cancelled", "session_id": session_id}

        if not settings.has_heygen_key or not session_id or str(session_id).startswith("sim-heygen-"):
            return {
                "status": "simulated",
                "provider": "heygen",
                "session_id": session_id,
                "avatar_id": settings.HEYGEN_AVATAR_ID,
                "task_text_preview": text[:60],
                "is_mock": True,
            }

        url = f"{settings.HEYGEN_BASE_URL.rstrip('/')}/streaming.task"
        headers = {
            "X-Api-Key": settings.HEYGEN_API_KEY,
            "Content-Type": "application/json",
        }
        payload = {
            "session_id": session_id,
            "text": text,
            "task_type": "repeat",
        }

        client = await self.get_client()
        try:
            response = await client.post(url, headers=headers, json=payload)
            response.raise_for_status()
            return response.json()
        except asyncio.CancelledError:
            logger.info("HeyGen avatar görevi iptal edildi (session=%s).", session_id)
            raise
        except Exception as exc:
            logger.warning(
                "HeyGen API hatası (%s), simulated avatar fallback yanıtı döndürülüyor.",
                exc,
            )
            return {
                "status": "simulated",
                "provider": "heygen_fallback",
                "session_id": session_id,
                "avatar_id": settings.HEYGEN_AVATAR_ID,
                "task_text_preview": text[:60],
                "fallback_reason": str(exc),
                "is_mock": True,
            }

    async def interrupt_heygen_avatar(self, heygen_session_id: str) -> Dict[str, Any]:
        """
        Mülakatçının sözü kesildiğinde HeyGen üzerindeki aktif video/avatar konuşmasını
        durdurmak için `streaming.interrupt` uç noktasını çağırır.
        """
        if not settings.has_heygen_key or not heygen_session_id or str(heygen_session_id).startswith("sim-heygen-"):
            return {
                "status": "interrupted_simulated",
                "heygen_session_id": heygen_session_id,
                "is_mock": True,
            }

        url = f"{settings.HEYGEN_BASE_URL.rstrip('/')}/streaming.interrupt"
        headers = {
            "X-Api-Key": settings.HEYGEN_API_KEY,
            "Content-Type": "application/json",
        }
        payload = {"session_id": heygen_session_id}

        client = await self.get_client()
        try:
            response = await client.post(url, headers=headers, json=payload)
            response.raise_for_status()
            return response.json()
        except Exception as exc:
            logger.warning("HeyGen interrupt çağrısı başarısız oldu (fallback): %s", exc)
            return {
                "status": "interrupted_simulated",
                "heygen_session_id": heygen_session_id,
                "detail": str(exc),
                "is_mock": True,
            }

    async def create_heygen_streaming_session(
        self,
        quality: str = "medium",
        avatar_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        HeyGen Interactive Avatar WebRTC oturumu başlatmak için `streaming.new`
        uç noktasını çağırır ve SDP offer + ICE sunucu bilgilerini döndürür.
        Anahtar yoksa güvenli simüle yanıt (SVG dudak senkronu aktif) döndürür.
        """
        resolved_avatar = avatar_id or settings.HEYGEN_AVATAR_ID
        if not settings.has_heygen_key:
            return {
                "status": "simulated",
                "heygen_session_id": f"sim-heygen-{resolved_avatar}",
                "avatar_id": resolved_avatar,
                "sdp": None,
                "ice_servers": [{"urls": "stun:stun.l.google.com:19302"}],
                "is_mock": True,
                "detail": "HEYGEN_API_KEY tanımlı değil; yerel 60 FPS dudak senkronlu SVG Avatar kullanılıyor.",
            }

        url = f"{settings.HEYGEN_BASE_URL.rstrip('/')}/streaming.new"
        headers = {
            "X-Api-Key": settings.HEYGEN_API_KEY,
            "Content-Type": "application/json",
        }
        payload = {
            "quality": quality,
            "avatar_name": resolved_avatar,
        }
        client = await self.get_client()
        try:
            resp = await client.post(url, headers=headers, json=payload)
            resp.raise_for_status()
            body = resp.json()
            data = body.get("data") or body
            return {
                "status": "ready",
                "heygen_session_id": data.get("session_id"),
                "avatar_id": resolved_avatar,
                "sdp": data.get("sdp"),
                "ice_servers": data.get("ice_servers2") or data.get("ice_servers") or [],
                "is_mock": False,
            }
        except Exception as exc:
            logger.warning("HeyGen streaming.new hatası (fallback): %s", exc)
            return {
                "status": "simulated",
                "heygen_session_id": f"sim-heygen-{resolved_avatar}",
                "avatar_id": resolved_avatar,
                "sdp": None,
                "ice_servers": [{"urls": "stun:stun.l.google.com:19302"}],
                "is_mock": True,
                "detail": str(exc),
            }

    async def start_heygen_streaming_session(
        self, heygen_session_id: str, sdp_answer: Dict[str, Any]
    ) -> Dict[str, Any]:
        """Tarayıcı SDP Answer'ını HeyGen `streaming.start` uç noktasına iletir."""
        if not settings.has_heygen_key or str(heygen_session_id).startswith("sim-heygen-"):
            return {
                "status": "started_simulated",
                "heygen_session_id": heygen_session_id,
                "is_mock": True,
            }

        url = f"{settings.HEYGEN_BASE_URL.rstrip('/')}/streaming.start"
        headers = {
            "X-Api-Key": settings.HEYGEN_API_KEY,
            "Content-Type": "application/json",
        }
        payload = {
            "session_id": heygen_session_id,
            "sdp": sdp_answer,
        }
        client = await self.get_client()
        try:
            resp = await client.post(url, headers=headers, json=payload)
            resp.raise_for_status()
            return {"status": "started", "heygen_session_id": heygen_session_id, "data": resp.json(), "is_mock": False}
        except Exception as exc:
            logger.warning("HeyGen streaming.start hatası (fallback): %s", exc)
            return {"status": "started_simulated", "heygen_session_id": heygen_session_id, "detail": str(exc), "is_mock": True}

    async def submit_heygen_ice_candidate(
        self, heygen_session_id: str, candidate: Dict[str, Any]
    ) -> Dict[str, Any]:
        """WebRTC ICE adayını HeyGen `streaming.ice` uç noktasına gönderir."""
        if not settings.has_heygen_key or str(heygen_session_id).startswith("sim-heygen-"):
            return {"status": "ice_simulated", "heygen_session_id": heygen_session_id, "is_mock": True}

        url = f"{settings.HEYGEN_BASE_URL.rstrip('/')}/streaming.ice"
        headers = {
            "X-Api-Key": settings.HEYGEN_API_KEY,
            "Content-Type": "application/json",
        }
        payload = {
            "session_id": heygen_session_id,
            "candidate": candidate,
        }
        client = await self.get_client()
        try:
            resp = await client.post(url, headers=headers, json=payload)
            resp.raise_for_status()
            return {"status": "ice_ok", "heygen_session_id": heygen_session_id, "is_mock": False}
        except Exception as exc:
            logger.warning("HeyGen streaming.ice hatası: %s", exc)
            return {"status": "ice_simulated", "heygen_session_id": heygen_session_id, "detail": str(exc), "is_mock": True}

    async def close_heygen_streaming_session(self, heygen_session_id: str) -> Dict[str, Any]:
        """Aktif HeyGen WebRTC oturumunu `streaming.stop` ile güvenli kapatır."""
        if not settings.has_heygen_key or str(heygen_session_id).startswith("sim-heygen-"):
            return {"status": "stopped_simulated", "heygen_session_id": heygen_session_id, "is_mock": True}

        url = f"{settings.HEYGEN_BASE_URL.rstrip('/')}/streaming.stop"
        headers = {
            "X-Api-Key": settings.HEYGEN_API_KEY,
            "Content-Type": "application/json",
        }
        client = await self.get_client()
        try:
            resp = await client.post(url, headers=headers, json={"session_id": heygen_session_id})
            resp.raise_for_status()
            return {"status": "stopped", "heygen_session_id": heygen_session_id, "is_mock": False}
        except Exception as exc:
            logger.warning("HeyGen streaming.stop hatası: %s", exc)
            return {"status": "stopped_simulated", "heygen_session_id": heygen_session_id, "detail": str(exc), "is_mock": True}

    @staticmethod
    def encode_audio_chunk_base64(chunk: bytes) -> str:
        """WebSocket JSON mesajlarında taşımak için ses baytlarını base64'e kodlar."""
        return base64.b64encode(chunk).decode("ascii")


media_service = ExternalMediaService()
