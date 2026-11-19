import asyncio
import sys
import uuid
from pathlib import Path
from typing import Any, Dict, List

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from langchain_core.messages import SystemMessage

from db.session import close_db, init_db
from routers.interview import interview_websocket_endpoint
from services.media_service import WordAlignmentAssembler, compute_word_weights, media_service
from services.session_manager import session_manager
from tests.test_interrupt_flow import MockAsyncWebSocket


def test_word_alignment_assembler_split_words_and_turkish_utf8() -> None:
    """
    ElevenLabs `/stream/with-timestamps` chunk sınırında bölünen Türkçe kelimelerin
    tek ve eksiksiz kelime zaman damgası (`word_timings`) olarak birleştirildiğini doğrular.
    """
    assembler = WordAlignmentAssembler()

    # Chunk 1: "Merhaba, çağ" -> "çağ" kelimesi chunk sınırında bölündü
    chunk1_chars = list("Merhaba, çağ")
    chunk1_starts = [round(i * 0.06, 3) for i in range(len(chunk1_chars))]
    chunk1_ends = [round((i + 1) * 0.06, 3) for i in range(len(chunk1_chars))]
    w1 = assembler.feed_alignment(
        {
            "characters": chunk1_chars,
            "character_start_times_seconds": chunk1_starts,
            "character_end_times_seconds": chunk1_ends,
        }
    )
    assert len(w1) == 1
    assert w1[0]["word"] == "Merhaba,"
    assert w1[0]["start_ms"] == 0
    assert w1[0]["end_ms"] == 480

    # Chunk 2: "rı merkezi!" (kümülatif zaman damgalarıyla devam)
    chunk2_chars = list("rı merkezi!")
    base_t = 0.72
    chunk2_starts = [round(base_t + i * 0.06, 3) for i in range(len(chunk2_chars))]
    chunk2_ends = [round(base_t + (i + 1) * 0.06, 3) for i in range(len(chunk2_chars))]
    w2 = assembler.feed_alignment(
        {
            "characters": chunk2_chars,
            "character_start_times_seconds": chunk2_starts,
            "character_end_times_seconds": chunk2_ends,
        }
    )
    w_tail = assembler.flush()

    assert [item["word"] for item in assembler.all_word_timings] == [
        "Merhaba,",
        "çağrı",
        "merkezi!",
    ]
    assert len(w2) == 1 and w2[0]["word"] == "çağrı"
    assert len(w_tail) == 1 and w_tail[0]["word"] == "merkezi!"

    # Monotonik zaman sırası doğrulaması
    for prev, curr in zip(assembler.all_word_timings, assembler.all_word_timings[1:]):
        assert prev["end_ms"] <= curr["start_ms"] + 1
        assert curr["end_ms"] > curr["start_ms"]


def test_word_alignment_assembler_handles_chunk_time_reset() -> None:
    """
    Bazı streaming modellerde her chunk'ta 0.0'dan sıfırlanan zaman damgalarının
    otomatik ofset ile monotonik hale getirildiğini doğrular.
    """
    assembler = WordAlignmentAssembler()
    assembler.feed_alignment(
        {
            "characters": list("İlk "),
            "character_start_times_seconds": [0.0, 0.1, 0.2, 0.3],
            "character_end_times_seconds": [0.1, 0.2, 0.3, 0.35],
        }
    )
    # 2. chunk 0.0'dan başlıyor!
    assembler.feed_alignment(
        {
            "characters": list("cümle."),
            "character_start_times_seconds": [0.0, 0.08, 0.16, 0.24, 0.32, 0.4],
            "character_end_times_seconds": [0.08, 0.16, 0.24, 0.32, 0.4, 0.5],
        }
    )
    assembler.flush()

    assert len(assembler.all_word_timings) == 2
    assert assembler.all_word_timings[0]["word"] == "İlk"
    assert assembler.all_word_timings[1]["word"] == "cümle."
    assert assembler.all_word_timings[1]["start_ms"] >= assembler.all_word_timings[0]["end_ms"]
    assert assembler.total_duration_ms >= 850


def test_compute_word_weights_ratios_and_punctuation_pauses() -> None:
    """Kelime ağırlık oranlarının [0.0, 1.0] aralığını tam kapladığını ve noktalama payını doğrular."""
    weights = compute_word_weights("Merhaba, sistem mimarinizde gecikmeyi nasıl çözdünüz?")
    assert len(weights) == 6
    assert weights[0]["start_ratio"] == 0.0
    assert weights[-1]["end_ratio"] == 1.0
    assert abs(sum(w["weight"] for w in weights) - 1.0) < 1e-4

    # Monotonik artış kontrolü
    for prev, curr in zip(weights, weights[1:]):
        assert curr["start_ratio"] >= prev["start_ratio"]
        assert curr["estimated_end_ms"] >= curr["estimated_start_ms"]


async def run_ws_client_clock_barge_in_sync_test() -> None:
    """
    Sunucu TTS paketlerini erken bitirse bile tarayıcı Master Audio Clock hâlâ ses
    çalıyorken (`playback_state: playing`) adayın araya girmesinin:
    1. Sunucu tarafından aktif konuşma kesilmesi olarak yakalandığını,
    2. İstemcinin bildirdiği tam kelime (`client_spoken_text`) ile LangGraph
       `interrupt_handler_node` kurtarma akışının tetiklendiğini,
    3. Eski `turn_id` ile gelen `playback_state` paketlerinin yok sayıldığını doğrular.
    """
    await init_db()
    session_id = str(uuid.uuid4())
    ctx = await session_manager.get_or_create_session(
        session_id=session_id,
        candidate_name="Deniz Kaya",
        role_title="Senior Backend Engineer",
    )

    mock_ws = MockAsyncWebSocket()
    ws_task = asyncio.create_task(
        interview_websocket_endpoint(websocket=mock_ws, session_id=session_id),
        name=f"ws-sync-test-{session_id}",
    )

    try:
        connected = await mock_ws.client_receive_json(timeout=5.0)
        assert connected["type"] == "session_connected"

        # Tur 1'i başlat ve sunucu akışının tamamlanmasını bekle
        await mock_ws.client_send_json({"type": "candidate_input", "text": "Merhaba, hazırım."})

        turn1_start: Dict[str, Any] = {}
        turn1_chunks: List[Dict[str, Any]] = []
        turn1_complete: Dict[str, Any] = {}

        while not turn1_complete:
            msg = await mock_ws.client_receive_json(timeout=15.0)
            mtype = msg.get("type")
            if mtype == "interviewer_text_start":
                turn1_start = msg
            elif mtype == "tts_audio_chunk":
                turn1_chunks.append(msg)
            elif mtype == "interviewer_turn_complete":
                turn1_complete = msg

        turn1_id = turn1_start["turn_id"]
        assert turn1_id == "turn-1"
        assert len(turn1_start.get("word_weights") or []) == len(turn1_start.get("words") or [])
        assert len(turn1_chunks) > 0
        assert all(c.get("turn_id") == turn1_id for c in turn1_chunks)
        assert turn1_complete.get("turn_id") == turn1_id
        assert len(turn1_complete.get("word_timings") or []) > 0
        assert (turn1_complete.get("total_duration_ms") or 0) > 0

        # Sunucu task'ı bitti, fakat tarayıcı sesi hâlâ 1.85. saniyede çalıyor!
        exact_client_heard = "Merhaba Deniz Kaya,"
        await mock_ws.client_send_json(
            {
                "type": "playback_state",
                "turn_id": turn1_id,
                "status": "playing",
                "playback_ms": 1850,
                "spoken_text": exact_client_heard,
            }
        )
        await asyncio.sleep(0.05)

        assert session_manager.is_interviewer_speaking(session_id) is True, (
            "Tarayıcı ses çalarken sunucu is_interviewer_speaking=True dönmelidir!"
        )
        assert ctx.client_spoken_text == exact_client_heard
        assert ctx.client_playback_ms == 1850

        # Aday tam bu saniyede sesli/yazılı araya giriyor (candidate_input + client_spoken_text)
        await mock_ws.client_send_json(
            {
                "type": "candidate_input",
                "text": "Kısa bir ekleme yapayım, son projemde FastAPI ve pgvector kullandım.",
                "turn_id": turn1_id,
                "client_spoken_text": exact_client_heard,
                "playback_ms": 1850,
            }
        )

        turn2_start: Dict[str, Any] = {}
        turn2_complete: Dict[str, Any] = {}
        while not turn2_complete:
            msg = await mock_ws.client_receive_json(timeout=15.0)
            mtype = msg.get("type")
            if mtype == "interviewer_text_start":
                turn2_start = msg
            elif mtype == "interviewer_turn_complete":
                turn2_complete = msg

        turn2_id = turn2_start["turn_id"]
        assert turn2_id == "turn-2"
        assert ctx.state.get("interruption_count", 0) >= 1, (
            "Oynatma ortasında kesme LangGraph interruption_count değerini artırmadı!"
        )

        # LangGraph kurtarma sistem notunun tam olarak istemcinin duyduğu kelimeyi içerdiğini doğrula
        recovery_notes = [
            str(m.content)
            for m in ctx.state.get("messages", [])
            if isinstance(m, SystemMessage)
            and "[SİSTEM KURTARMA NOTU - SÖZ KESME (INTERRUPT)]" in str(m.content)
        ]
        assert recovery_notes, "Kurtarma sistem notu bulunamadı!"
        assert exact_client_heard in recovery_notes[-1], (
            f"Kurtarma notu istemcinin duyduğu kesin metni ('{exact_client_heard}') içermiyor!"
        )

        # Stale turn_id koruması: turn-1'den geç gelen playback_state turn-2 durumunu bozmamalı
        accepted_stale = session_manager.update_client_playback_state(
            session_id=session_id,
            turn_id=turn1_id,
            status="playing",
            playback_ms=9999,
            spoken_text="STALE_TEXT",
        )
        assert accepted_stale is False
        assert ctx.client_spoken_text != "STALE_TEXT"

    finally:
        await mock_ws.client_close()
        try:
            await asyncio.wait_for(ws_task, timeout=5.0)
        except Exception:
            ws_task.cancel()
        await media_service.close()
        await close_db()


def test_ws_client_clock_barge_in_sync() -> None:
    asyncio.run(run_ws_client_clock_barge_in_sync_test())


if __name__ == "__main__":
    print("=" * 84)
    print("A/V/T SENKRONİZASYON MOTORU — OTOMATİK DOĞRULAMA TESTLERİ")
    print("=" * 84)
    test_word_alignment_assembler_split_words_and_turkish_utf8()
    print("  [PASS] WordAlignmentAssembler: bölünmüş Türkçe kelime + kümülatif zaman damgası")
    test_word_alignment_assembler_handles_chunk_time_reset()
    print("  [PASS] WordAlignmentAssembler: chunk bazlı 0.0 zaman sıfırlama ofset koruması")
    test_compute_word_weights_ratios_and_punctuation_pauses()
    print("  [PASS] compute_word_weights: [0.0..1.0] oran ve noktalama nefes payı")
    test_ws_client_clock_barge_in_sync()
    print("  [PASS] WebSocket Master Clock + mid-playback barge-in + stale turn_id koruması")
    print("=" * 84)
    print("[SONUÇ: TÜM A/V/T SENKRONİZASYON TESTLERİ BAŞARILI]")
    print("=" * 84)
