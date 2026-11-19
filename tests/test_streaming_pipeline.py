import asyncio
import sys
import uuid
from pathlib import Path
from typing import Any, Dict, List

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from agents.graph import SentenceStreamSplitter
from db.session import close_db, init_db
from routers.interview import interview_websocket_endpoint
from services.media_service import media_service
from services.session_manager import session_manager
from tests.test_interrupt_flow import MockAsyncWebSocket


def test_sentence_stream_splitter_abbreviations_and_streaming() -> None:
    """
    Token bazlı gelen metnin kısaltmaları (Dr., vb., Node.js, 2.5) bölmeden
    doğal konuşma cümlelerine ayrıldığını doğrular.
    """
    splitter = SentenceStreamSplitter(min_chars=24)
    tokens = [
        "Merhaba ",
        "Dr. ",
        "Deniz, ",
        "Node.js ",
        "ve FastAPI ",
        "v2.5 ",
        "mimarinizi ",
        "inceledim. ",
        "Özellikle ",
        "pgvector ",
        "vb. ",
        "bileşenlerde ",
        "gecikmeyi ",
        "nasıl ",
        "düşürdünüz? ",
        "Kısaca ",
        "paylaşır ",
        "mısınız?",
    ]

    emitted: List[str] = []
    for tok in tokens:
        emitted.extend(splitter.feed(tok))
    emitted.extend(splitter.flush())

    assert len(emitted) == 3, f"3 cümle bekleniyordu, gelen ({len(emitted)}): {emitted}"
    assert "Dr. Deniz" in emitted[0] and "v2.5" in emitted[0]
    assert "pgvector vb." in emitted[1] and emitted[1].endswith("?")
    assert emitted[2] == "Kısaca paylaşır mısınız?"


def test_sentence_stream_splitter_merges_short_interjection() -> None:
    """Çok kısa açılış ifadelerinin (örn. 'Harika!') sonraki cümleyle birleştiğini doğrular."""
    splitter = SentenceStreamSplitter(min_chars=24)
    out = splitter.feed("Harika! Şimdi Kubernetes ölçekleme yaklaşımınızdan bahseder misiniz? ")
    out.extend(splitter.flush())
    assert len(out) == 1
    assert out[0].startswith("Harika!")
    assert out[0].endswith("misiniz?")


async def run_ws_multi_sentence_streaming_test() -> None:
    """
    Streaming LLM -> Cümle Bazlı Paralel TTS WebSocket hattının:
    1. İlk cümleyi `interviewer_text_start` ile anında başlattığını,
    2. Sonraki cümleleri `interviewer_text_append` ile kesintisiz genişlettiğini,
    3. Çoklu cümle boyunca `word_timings` indeks ve milisaniye değerlerinin monotonik
       arttığını ve `ttfb_ms` telemetrisinin üretildiğini doğrular.
    """
    await init_db()
    session_id = str(uuid.uuid4())
    await session_manager.get_or_create_session(
        session_id=session_id,
        candidate_name="Deniz Kaya",
        role_title="Senior Backend & AI Engineer",
    )

    mock_ws = MockAsyncWebSocket()
    ws_task = asyncio.create_task(
        interview_websocket_endpoint(websocket=mock_ws, session_id=session_id),
        name=f"ws-streaming-test-{session_id}",
    )

    try:
        connected = await mock_ws.client_receive_json(timeout=5.0)
        assert connected["type"] == "session_connected"

        await mock_ws.client_send_json(
            {"type": "candidate_input", "text": "Merhaba, FastAPI ve LangGraph üzerine çalıştım."}
        )

        text_start: Dict[str, Any] = {}
        text_appends: List[Dict[str, Any]] = []
        tts_chunks: List[Dict[str, Any]] = []
        turn_complete: Dict[str, Any] = {}

        while not turn_complete:
            msg = await mock_ws.client_receive_json(timeout=20.0)
            mtype = msg.get("type")
            if mtype == "interviewer_text_start":
                text_start = msg
            elif mtype == "interviewer_text_append":
                text_appends.append(msg)
            elif mtype == "tts_audio_chunk":
                tts_chunks.append(msg)
            elif mtype == "interviewer_turn_complete":
                turn_complete = msg

        assert text_start.get("streaming_sentences") is True
        assert len(text_appends) >= 1, "Çok cümleli yanıtta interviewer_text_append bekleniyordu!"
        assert (turn_complete.get("sentences_count") or 0) >= 2
        assert isinstance(turn_complete.get("ttfb_ms"), int)
        assert tts_chunks[0].get("ttfb_ms") is not None

        # Monotonik çoklu-cümle word_timings doğrulaması
        all_timings = turn_complete.get("word_timings") or []
        assert len(all_timings) == len(turn_complete.get("words") or []), (
            f"word_timings ({len(all_timings)}) ile kelime sayısı ({len(turn_complete.get('words') or [])}) eşleşmiyor!"
        )
        for prev, curr in zip(all_timings, all_timings[1:]):
            assert curr["index"] > prev["index"], "Kelime indeksleri kesin artan olmalıdır!"
            assert curr["start_ms"] >= prev["start_ms"], "Kelime başlangıç ms monotonik olmalıdır!"
            assert curr["end_ms"] > curr["start_ms"]

        # Birden fazla sentence_index paketi üretildiğini doğrula
        seen_sentences = {c.get("sentence_index") for c in tts_chunks}
        assert len(seen_sentences) >= 2, f"En az 2 cümle ses paketi bekleniyordu: {seen_sentences}"

    finally:
        await mock_ws.client_close()
        try:
            await asyncio.wait_for(ws_task, timeout=5.0)
        except Exception:
            ws_task.cancel()
        await media_service.close()
        await close_db()


def test_ws_multi_sentence_streaming() -> None:
    asyncio.run(run_ws_multi_sentence_streaming_test())


if __name__ == "__main__":
    print("=" * 84)
    print("MİLESTONE 1 — STREAMING LLM → CÜMLE BAZLI PARALEL TTS TESTLERİ")
    print("=" * 84)
    test_sentence_stream_splitter_abbreviations_and_streaming()
    print("  [PASS] SentenceStreamSplitter: kısaltma ve sürüm korumalı akış bölme")
    test_sentence_stream_splitter_merges_short_interjection()
    print("  [PASS] SentenceStreamSplitter: kısa ünlem/açılış birleştirme")
    test_ws_multi_sentence_streaming()
    print("  [PASS] WebSocket Streaming LLM -> Cümle Bazlı Paralel TTS + monotonik zaman çizelgesi")
    print("=" * 84)
    print("[SONUÇ: MİLESTONE 1 TÜM TESTLER BAŞARILI]")
    print("=" * 84)
