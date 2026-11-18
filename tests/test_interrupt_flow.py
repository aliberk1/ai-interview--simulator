import asyncio
import sys
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

# Proje kök dizinini Python modül arama yoluna ekle
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from fastapi import WebSocketDisconnect
from langchain_core.messages import SystemMessage

from db.models import InterviewSession
from db.rag import list_session_document_chunks, store_document_chunks_batch
from db.session import AsyncSessionLocal, close_db, init_db, is_db_online
from routers.interview import interview_websocket_endpoint
from services.media_service import media_service
from services.resume_service import (
    PageText,
    chunk_resume_text,
    extract_candidate_highlights,
    extract_text_from_pdf_bytes,
)
from services.session_manager import session_manager


class MockAsyncWebSocket:
    """
    Harici bir uvicorn sunucusu ayağa kaldırmaya gerek kalmadan doğrudan
    `interview_websocket_endpoint(websocket, session_id)` fonksiyonunu arka planda
    bir `asyncio.Task` olarak çalıştıran iki yönlü `asyncio.Queue` tabanlı sahte WebSocket.
    """

    _CLOSE_SENTINEL = object()

    def __init__(self) -> None:
        self._client_to_server: asyncio.Queue[Any] = asyncio.Queue()
        self._server_to_client: asyncio.Queue[Dict[str, Any]] = asyncio.Queue()
        self.accepted: bool = False
        self.closed: bool = False
        self.sent_history: List[Dict[str, Any]] = []

    async def accept(self) -> None:
        self.accepted = True

    async def receive_json(self) -> Dict[str, Any]:
        item = await self._client_to_server.get()
        if item is self._CLOSE_SENTINEL:
            self.closed = True
            raise WebSocketDisconnect(code=1000)
        return item

    async def send_json(self, data: Dict[str, Any]) -> None:
        if self.closed:
            raise RuntimeError("WebSocket bağlantısı kapalı.")
        self.sent_history.append(data)
        await self._server_to_client.put(data)

    # --- İstemci (Test) Tarafı Yardımcı Metodları ---

    async def client_send_json(self, payload: Dict[str, Any]) -> None:
        """İstemciden sunucuya (WebSocket endpoint'ine) JSON mesajı gönderir."""
        await self._client_to_server.put(payload)

    async def client_receive_json(self, timeout: float = 10.0) -> Dict[str, Any]:
        """Sunucudan (WebSocket endpoint'inden) gelen sıradaki JSON mesajını okur."""
        return await asyncio.wait_for(self._server_to_client.get(), timeout=timeout)

    async def client_close(self) -> None:
        """İstemci tarafından WebSocket bağlantısını sonlandırır."""
        await self._client_to_server.put(self._CLOSE_SENTINEL)


def _build_sample_resume_pdf_bytes(resume_text: str) -> bytes:
    """
    `pypdf` ile okunabilir geçerli bir tek sayfalı PDF byte akışı üretir.
    Böylece `extract_text_from_pdf_bytes` uçtan uca gerçek PDF verisiyle test edilir.
    """
    def _escape_pdf_text(val: str) -> str:
        # PDF standart Type1 Helvetica fontu için Türkçe karakterleri ASCII karşılıklarına normalize et
        tr_map = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosuCGIOSU")
        clean = val.translate(tr_map)
        return clean.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    lines = [line.strip() for line in resume_text.strip().splitlines() if line.strip()]
    content_ops = ["BT", "/F1 10 Tf", "50 780 Td", "14 TL"]
    for line in lines:
        content_ops.append(f"({_escape_pdf_text(line)}) Tj T*")
    content_ops.append("ET")
    stream_bytes = "\n".join(content_ops).encode("latin-1", errors="ignore")

    objects: List[bytes] = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 842] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>\nendobj\n",
        b"4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
        f"5 0 obj\n<< /Length {len(stream_bytes)} >>\nstream\n".encode("ascii")
        + stream_bytes
        + b"\nendstream\nendobj\n",
    ]

    pdf = bytearray(b"%PDF-1.4\n")
    offsets: List[int] = [0]
    for obj in objects:
        offsets.append(len(pdf))
        pdf.extend(obj)

    xref_pos = len(pdf)
    pdf.extend(f"xref\n0 {len(offsets)}\n".encode("ascii"))
    pdf.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        pdf.extend(f"{off:010d} 00000 n \n".encode("ascii"))

    pdf.extend(
        f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode(
            "ascii"
        )
    )
    return bytes(pdf)


SAMPLE_CANDIDATE_RESUME = """
Summary
Kıdemli Backend ve Dağıtık Sistemler Mühendisi. Yüksek eşzamanlı (high-concurrency) asenkron mikroservis mimarileri, gerçek zamanlı ses/video iletişim altyapıları ve yapay zeka ajan iş akışları konusunda 7+ yıl deneyim.

Experience
Senior Backend Engineer - CloudScale AI (2022 - Günümüz)
FastAPI, Asyncio ve WebRTC kullanarak gerçek zamanlı sesli mülakat ve iletişim servislerini tasarladı.
Yüksek trafikli mikroservis projesinde mesaj kuyruğu darboğazını çözmek için RabbitMQ, FastAPI ve pgvector tabanlı asenkron olay güdümlü (event-driven) mimariye geçişi yönetti.
Kubernetes üzerinde çalışan servislerde kuyruk gecikmesini %75 düşürdü.

Projects
Otonom Mülakat Simülatörü ve Gerçek Zamanlı RAG Motoru
LangGraph, FastAPI, PostgreSQL ve pgvector kullanarak söz kesilebilir (interruptible / barge-in) otonom mülakat durumu yöneticisi geliştirdi.
Mikroservis projesinde Kafka yerine RabbitMQ, FastAPI ve pgvector kullanarak vektör indeksleme ve mesajlaşma darboğazını çözdü.
WebRTC ve WebSocket üzerinden düşük gecikmeli ses akışı sağladı.

Skills
Python, FastAPI, Asyncio, LangGraph, pgvector, PostgreSQL, RabbitMQ, Kubernetes, Docker, WebRTC, WebSocket, Redis, Microservices
"""


async def run_end_to_end_interrupt_simulation() -> None:
    print("=" * 88)
    print("OTONOM MÜLAKAT SİMÜLATÖRÜ - UÇTAN UCA ASENKRON INTERRUPT & PGVECTOR RAG TESTİ")
    print("=" * 88)

    # =========================================================================
    # ADIM 1 — Oturum Başlatma ve CV Yükleme (RAG Kaydı)
    # =========================================================================
    print("\n[ADIM 1] Oturum Başlatma, CV Ayrıştırma ve pgvector RAG Kaydı Başlatılıyor...")
    await init_db()
    db_healthy = is_db_online()
    print(f"  -> PostgreSQL + pgvector Bağlantı Durumu: {'AKTİF' if db_healthy else 'BELLEK İÇİ PGVECTOR FALLBACK AKTİF'}")

    session_uuid = uuid.uuid4()
    session_id = str(session_uuid)
    candidate_name = "Deniz Kaya"
    role_title = "Senior Backend & AI Engineer"

    ctx = await session_manager.get_or_create_session(
        session_id=session_id,
        candidate_name=candidate_name,
        role_title=role_title,
    )

    # 1.a) Gerçek PDF byte akışı üzerinden extract_text_from_pdf_bytes doğrulaması
    pdf_bytes = _build_sample_resume_pdf_bytes(SAMPLE_CANDIDATE_RESUME)
    extracted_pdf_pages = await extract_text_from_pdf_bytes(pdf_bytes)
    assert len(extracted_pdf_pages) >= 1, "PDF byte akışından sayfa metni çıkarılamadı!"

    # Türkçe karakterlerin de tam korunduğu zengin sayfa temsiliyle semantik parçalama
    pages = [PageText(page_number=1, text=SAMPLE_CANDIDATE_RESUME.strip())]
    resume_chunks = await chunk_resume_text(
        pages=pages,
        filename="deniz_kaya_cv.pdf",
        chunk_size=350,
        chunk_overlap=50,
    )
    assert len(resume_chunks) >= 3, "CV yeterince anlamlı bölüme (chunk) ayrıştırılamadı!"

    highlights = extract_candidate_highlights(
        pages=pages,
        chunks=resume_chunks,
        filename="deniz_kaya_cv.pdf",
    )

    # Beklenen anahtar teknolojilerin tespit edildiğini doğrula
    for expected_tech in ("FastAPI", "LangGraph", "pgvector", "RabbitMQ", "Kubernetes", "WebRTC"):
        assert expected_tech in highlights["detected_skills"], (
            f"Beklenen teknoloji ({expected_tech}) CV'de tespit edilemedi!"
        )

    # Aktif oturumun candidate_profile bilgisini bu CV verisiyle güncelle
    async with ctx.lock:
        profile = dict(ctx.state.get("candidate_profile") or {})
        profile.update(highlights)
        ctx.state["candidate_profile"] = profile

    # Veritabanına InterviewSession ve pgvector document_chunks kayıtlarını yaz
    stored_db_chunks = []
    async with AsyncSessionLocal() as db:
        db_session_obj = InterviewSession(
            id=session_uuid,
            candidate_name=candidate_name,
            role_title=role_title,
            current_stage="introduction",
            state_snapshot={"candidate_profile": ctx.state["candidate_profile"], "turn_count": 0},
        )
        if db_healthy:
            try:
                db.add(db_session_obj)
                await db.commit()
            except Exception:
                await db.rollback()

        stored_db_chunks = await store_document_chunks_batch(
            db=db,
            chunks=[c.to_dict() for c in resume_chunks],
            session_id=session_uuid,
            source_type="resume",
            replace_existing_source=True,
        )
        listed_chunks = await list_session_document_chunks(db=db, session_id=session_uuid)

    assert len(stored_db_chunks) == len(resume_chunks), "pgvector tablosuna tüm CV parçaları kaydedilemedi!"
    assert len(listed_chunks) == len(resume_chunks), "Kaydedilen CV parçaları pgvector'den listelenemedi!"

    print(f"  -> Oturum Oluşturuldu       : session_id={session_id}")
    print(f"  -> Aday / Pozisyon          : {candidate_name} ({role_title})")
    print(f"  -> Tespit Edilen Bölümler   : {highlights['detected_sections']}")
    print(f"  -> Tespit Edilen Yetenekler : {highlights['detected_skills']}")
    print(f"  -> pgvector Kayıtlı Chunk   : {len(stored_db_chunks)} adet semantik CV parçası kaydedildi.")

    # =========================================================================
    # ADIM 2 — Mülakatçının İlk Sorusunu Tetikleme ve Akışı İzleme
    # =========================================================================
    print("\n[ADIM 2] Sahte WebSocket Bağlantısı Açılıyor ve Mülakatçının İlk Sorusu Tetikleniyor...")
    mock_ws = MockAsyncWebSocket()
    ws_endpoint_task = asyncio.create_task(
        interview_websocket_endpoint(websocket=mock_ws, session_id=session_id),
        name=f"ws-endpoint-sim-{session_id}",
    )

    try:
        # 2.a) Bağlantı onay mesajını (session_connected) doğrula
        connected_msg = await mock_ws.client_receive_json(timeout=5.0)
        assert connected_msg["type"] == "session_connected", (
            f"Beklenen 'session_connected', gelen: {connected_msg}"
        )
        assert connected_msg["session_id"] == session_id
        print(f"  -> WebSocket Bağlandı       : {connected_msg}")

        # 2.b) Adaydan ilk mesajı gönder
        first_input = {"type": "candidate_input", "text": "Merhaba, mülakata hazırım."}
        print(f"  -> Aday Mesajı Gönderildi   : {first_input['text']}")
        await mock_ws.client_send_json(first_input)

        # 2.c) Mülakatçının interviewer_text_start, avatar_stream_sync ve ilk birkaç tts_audio_chunk mesajlarını yakala
        first_turn_text_msg: Optional[Dict[str, Any]] = None
        first_turn_avatar_msg: Optional[Dict[str, Any]] = None
        initial_tts_chunks: List[Dict[str, Any]] = []

        while len(initial_tts_chunks) < 3:
            msg = await mock_ws.client_receive_json(timeout=10.0)
            mtype = msg.get("type")
            if mtype == "interviewer_text_start":
                first_turn_text_msg = msg
                print(f"  -> [interviewer_text_start] : \"{msg['text'][:95]}...\"")
            elif mtype == "avatar_stream_sync":
                first_turn_avatar_msg = msg
                print(f"  -> [avatar_stream_sync]     : status={msg['heygen'].get('status')} | provider={msg['heygen'].get('provider', 'heygen')}")
            elif mtype == "tts_audio_chunk":
                initial_tts_chunks.append(msg)
                print(
                    f"  -> [tts_audio_chunk #{len(initial_tts_chunks)}]     : "
                    f"spoken_progress=\"{msg.get('spoken_progress')}\""
                )
            elif mtype == "interviewer_turn_complete":
                raise AssertionError(
                    "Mülakatçı konuşması söz kesilmeden önce erken tamamlandı!"
                )

        assert first_turn_text_msg is not None, "interviewer_text_start mesajı alınamadı!"
        assert first_turn_avatar_msg is not None, "avatar_stream_sync mesajı alınamadı!"
        assert len(initial_tts_chunks) == 3, "İlk TTS ses paketleri yakalanamadı!"

        full_first_response = first_turn_text_msg["text"]
        partial_before_interrupt = initial_tts_chunks[-1]["spoken_progress"]
        assert len(partial_before_interrupt) < len(full_first_response), (
            "Söz kesme anında kısmi metin tam metinden kısa olmalıdır!"
        )

        # =========================================================================
        # ADIM 3 — Konuşmanın Ortasında Söz Kesme (vad_speech_start & interrupt)
        # =========================================================================
        print("\n[ADIM 3] Mülakatçı Konuşurken Söz Kesme (VAD Barge-In & Interrupt) Gönderiliyor...")
        print(f"  -> Kesilme Anında Söylenen  : \"{partial_before_interrupt}\"")

        # 3.a) Önce vad_speech_start sinyali göndererek aktif TTS ve HeyGen akışını anında kes
        await mock_ws.client_send_json({"type": "vad_speech_start"})

        interrupted_event_msg: Optional[Dict[str, Any]] = None
        vad_ack_msg: Optional[Dict[str, Any]] = None

        while interrupted_event_msg is None or vad_ack_msg is None:
            msg = await mock_ws.client_receive_json(timeout=5.0)
            mtype = msg.get("type")
            if mtype == "interviewer_interrupted":
                interrupted_event_msg = msg
                print(
                    f"  -> [interviewer_interrupted]: Aktif TTS/Avatar görevi iptal edildi! "
                    f"partial_spoken_text=\"{msg.get('partial_spoken_text')}\""
                )
            elif mtype == "interrupt_acknowledged":
                vad_ack_msg = msg
                print(
                    f"  -> [interrupt_acknowledged] : VAD kesmesi onaylandı! "
                    f"interrupted_partial_response=\"{msg.get('interrupted_partial_response')}\""
                )

        assert interrupted_event_msg is not None, "interviewer_interrupted mesajı alınamadı!"
        assert vad_ack_msg is not None, "VAD için interrupt_acknowledged mesajı alınamadı!"
        assert vad_ack_msg.get("interrupted_partial_response"), (
            "Yarıda kalan mülakatçı cümlesi (interrupted_partial_response) kaydedilmedi!"
        )
        assert ctx.state.get("is_interrupted") is True, (
            "VAD sinyali sonrası LangGraph state içinde is_interrupted=True olmadı!"
        )

        # 3.b) Hemen ardından adayın araya girdiği ve CV'deki spesifik teknolojilere değinen interrupt mesajını gönder
        barge_in_statement = (
            "Pardon sözünüzü kesiyorum ama CV'mdeki mikroservis projesinde Kafka yerine "
            "RabbitMQ, FastAPI ve pgvector kullanarak darboğazı çözmüştük."
        )
        print(f"  -> Aday Barge-In Cümlesi    : \"{barge_in_statement}\"")
        await mock_ws.client_send_json(
            {
                "type": "interrupt",
                "text": barge_in_statement,
            }
        )

        # =========================================================================
        # ADIM 4 — Kurtarma Yanıtı ve Yeni RAG Bağlamı Doğrulaması
        # =========================================================================
        print("\n[ADIM 4] LangGraph Kurtarma Akışı (Düğüm 3 -> Düğüm 1 -> Düğüm 2) ve Yeni RAG Doğrulanıyor...")

        barge_in_ack_msg: Optional[Dict[str, Any]] = None
        recovery_text_msg: Optional[Dict[str, Any]] = None
        recovery_avatar_msg: Optional[Dict[str, Any]] = None
        recovery_tts_chunks: List[Dict[str, Any]] = []
        recovery_complete_msg: Optional[Dict[str, Any]] = None

        while recovery_complete_msg is None:
            msg = await mock_ws.client_receive_json(timeout=15.0)
            mtype = msg.get("type")
            if mtype == "interrupt_acknowledged":
                barge_in_ack_msg = msg
                print(
                    f"  -> [interrupt_acknowledged] : Barge-in metni alındı: "
                    f"\"{msg.get('barge_in_text')[:70]}...\""
                )
            elif mtype == "interviewer_text_start":
                recovery_text_msg = msg
                print(f"  -> [interviewer_text_start] : Kurtarma Yanıtı: \"{msg.get('text')}\"")
            elif mtype == "avatar_stream_sync":
                recovery_avatar_msg = msg
                print(f"  -> [avatar_stream_sync]     : status={msg['heygen'].get('status')}")
            elif mtype == "tts_audio_chunk":
                recovery_tts_chunks.append(msg)
            elif mtype == "interviewer_turn_complete":
                recovery_complete_msg = msg
                print(
                    f"  -> [interviewer_turn_complete]: Kurtarma turu tamamlandı! "
                    f"(Toplam {len(recovery_tts_chunks)} TTS ses paketi akıtıldı, stage={msg.get('stage')})"
                )

        # --- Assert Kontrolleri ---
        assert barge_in_ack_msg is not None, "Barge-in interrupt_acknowledged mesajı alınamadı!"
        assert recovery_text_msg is not None, "Kurtarma interviewer_text_start mesajı alınamadı!"
        assert recovery_avatar_msg is not None, "Kurtarma avatar_stream_sync mesajı alınamadı!"
        assert len(recovery_tts_chunks) > 0, "Kurtarma yanıtı için TTS ses paketleri akıtılmadı!"
        assert recovery_complete_msg is not None, "Kurtarma yanıtı interviewer_turn_complete ile tamamlanmadı!"

        final_state = ctx.state

        # 1. interruption_count değerinin arttığını doğrula
        interruption_count = final_state.get("interruption_count", 0)
        assert interruption_count >= 1, (
            f"interruption_count artmadı! Mevcut değer: {interruption_count}"
        )
        print(f"  -> Doğrulama 1 (Sayıcı)     : interruption_count = {interruption_count} (BAŞARILI)")

        # 2. messages geçmişine [SİSTEM KURTARMA NOTU - SÖZ KESME (INTERRUPT)] sistem mesajının eklendiğini doğrula
        messages = final_state.get("messages", [])
        recovery_system_messages = [
            m
            for m in messages
            if isinstance(m, SystemMessage)
            and "[SİSTEM KURTARMA NOTU - SÖZ KESME (INTERRUPT)]" in str(m.content)
        ]
        assert len(recovery_system_messages) >= 1, (
            "Mesaj geçmişinde '[SİSTEM KURTARMA NOTU - SÖZ KESME (INTERRUPT)]' sistem mesajı bulunamadı!"
        )
        print(
            "  -> Doğrulama 2 (Sistem Notu): '[SİSTEM KURTARMA NOTU - SÖZ KESME (INTERRUPT)]' "
            "mesaj geçmişinde doğrulandı (BAŞARILI)"
        )

        # 3. pgvector'den adayın araya girdiği cümleye (RabbitMQ, FastAPI, pgvector) uygun yeni RAG parçalarının çekildiğini doğrula
        rag_context = final_state.get("rag_context", [])
        retrieved_competencies = final_state.get("candidate_profile", {}).get(
            "retrieved_competencies", []
        )
        assert len(rag_context) > 0, "pgvector'den rag_context parçaları çekilemedi!"

        combined_rag_text = " ".join(rag_context).lower()
        for expected_kw in ("rabbitmq", "fastapi", "pgvector"):
            assert expected_kw in combined_rag_text, (
                f"Çekilen RAG bağlamında '{expected_kw}' anahtar kelimesi bulunamadı!"
            )
        for expected_comp in ("RabbitMQ", "FastAPI", "pgvector"):
            assert expected_comp in retrieved_competencies, (
                f"candidate_profile['retrieved_competencies'] içinde '{expected_comp}' bulunamadı!"
            )

        print(
            f"  -> Doğrulama 3 (pgvector)   : {len(rag_context)} RAG parçası çekildi; "
            f"En üst eşleşme: \"{rag_context[0][:90]}...\" (BAŞARILI)"
        )
        print(
            f"  -> Doğrulama 4 (Yetkinlik)  : retrieved_competencies = {retrieved_competencies} (BAŞARILI)"
        )

        # 4. Kurtarma yanıtı sonrasında is_interrupted bayrağının sıfırlandığını doğrula
        assert final_state.get("is_interrupted") is False, (
            "interviewer_llm_node sonrasında is_interrupted bayrağı False olarak sıfırlanmadı!"
        )
        print("  -> Doğrulama 5 (Durum Reset): is_interrupted = False olarak sıfırlandı (BAŞARILI)")

        print("\n" + "=" * 88)
        print("[SONUÇ: TÜM TESTLER BAŞARILI] WebSocket, pgvector RAG ve LangGraph Interrupt Akışı Doğrulandı!")
        print("=" * 88)

    finally:
        await mock_ws.client_close()
        try:
            await asyncio.wait_for(ws_endpoint_task, timeout=5.0)
        except Exception:
            ws_endpoint_task.cancel()
        await media_service.close()
        await close_db()


def test_end_to_end_interrupt_flow() -> None:
    """Pytest uyumlu senkron sarmalayıcı (wrapper) test fonksiyonu."""
    asyncio.run(run_end_to_end_interrupt_simulation())


if __name__ == "__main__":
    asyncio.run(run_end_to_end_interrupt_simulation())
