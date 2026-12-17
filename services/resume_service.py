import asyncio
import io
import logging
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple
from config import settings

logger = logging.getLogger(__name__)


@dataclass
class PageText:
    """PDF içindeki tek bir sayfanın ayrıştırılmış metin temsili."""

    page_number: int
    text: str


@dataclass
class ResumeChunk:
    """Semantik/bölüm duyarlı (section-aware) parçalanmış özgeçmiş parçası."""

    chunk_index: int
    section: str
    page_number: int
    content: str
    raw_text: str
    metadata_json: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "chunk_index": self.chunk_index,
            "section": self.section,
            "page_number": self.page_number,
            "content": self.content,
            "raw_text": self.raw_text,
            "metadata_json": self.metadata_json,
        }


# Özgeçmiş bölüm başlıklarını (Türkçe & İngilizce) yakalamak için kurallar
SECTION_PATTERNS: List[Tuple[str, re.Pattern[str]]] = [
    (
        "Summary",
        re.compile(
            r"^(?:özet|profesyonel\s+özet|hakkımda|profil|summary|professional\s+summary|about\s+me|profile|objective|career\s+objective)\s*:?$",
            re.IGNORECASE,
        ),
    ),
    (
        "Experience",
        re.compile(
            r"^(?:deneyim|iş\s+deneyimi|profesyonel\s+deneyim|çalışma\s+geçmişi|tecrübe|experience|work\s+experience|professional\s+experience|employment\s+history|work\s+history|career\s+history)\s*:?$",
            re.IGNORECASE,
        ),
    ),
    (
        "Education",
        re.compile(
            r"^(?:eğitim|eğitim\s+bilgileri|akademik\s+geçmiş|education|academic\s+background|qualifications)\s*:?$",
            re.IGNORECASE,
        ),
    ),
    (
        "Skills",
        re.compile(
            r"^(?:yetenekler|teknik\s+yetenekler|beceriler|yetkinlikler|teknolojiler|skills|technical\s+skills|core\s+competencies|tech\s+stack|technologies)\s*:?$",
            re.IGNORECASE,
        ),
    ),
    (
        "Projects",
        re.compile(
            r"^(?:projeler|kişisel\s+projeler|önemli\s+projeler|projects|key\s+projects|personal\s+projects|selected\s+projects)\s*:?$",
            re.IGNORECASE,
        ),
    ),
    (
        "Certifications",
        re.compile(
            r"^(?:sertifikalar|kurslar|ödüller|başarılar|certifications|certificates|licenses\s*&\s*certifications|courses|awards|achievements)\s*:?$",
            re.IGNORECASE,
        ),
    ),
    (
        "Languages",
        re.compile(
            r"^(?:diller|yabancı\s+diller|languages|spoken\s+languages)\s*:?$",
            re.IGNORECASE,
        ),
    ),
]

# Teknik mülakatlarda aday profilini zenginleştirmek için aranan anahtar kelimeler
KNOWN_TECH_KEYWORDS: List[str] = [
    "Python",
    "FastAPI",
    "Django",
    "Flask",
    "Asyncio",
    "LangGraph",
    "LangChain",
    "OpenAI",
    "LLM",
    "RAG",
    "pgvector",
    "PostgreSQL",
    "SQLAlchemy",
    "Redis",
    "Docker",
    "Kubernetes",
    "AWS",
    "GCP",
    "Azure",
    "WebRTC",
    "WebSocket",
    "gRPC",
    "Kafka",
    "RabbitMQ",
    "Celery",
    "TypeScript",
    "JavaScript",
    "React",
    "Next.js",
    "Node.js",
    "Go",
    "Rust",
    "Java",
    "Spring Boot",
    "C#",
    ".NET",
    "Microservices",
    "CI/CD",
    "Git",
    "PyTorch",
    "TensorFlow",
]


def _normalize_text(text: str) -> str:
    """Ham PDF metnini temizler; unicode normalizasyonu ve bozuk satır sonu düzeltmeleri yapar."""
    normalized = unicodedata.normalize("NFKC", text)
    normalized = normalized.replace("\r\n", "\n").replace("\r", "\n")
    # PDF'lerde sık görülen tire ile bölünmüş satır sonlarını birleştir
    normalized = re.sub(r"(\w)-\n(\w)", r"\1\2", normalized)
    # Yatay fazla boşlukları tek boşluğa indir
    normalized = re.sub(r"[ \t\f\v]+", " ", normalized)
    # 3 veya daha fazla ardışık boş satırı 2 satıra indir
    normalized = re.sub(r"\n{3,}", "\n\n", normalized)
    return normalized.strip()


def _detect_section_header(line: str) -> Optional[str]:
    """Satırın bir özgeçmiş bölüm başlığı olup olmadığını tespit eder."""
    cleaned = re.sub(r"^[\-\*\•\#\d\.\)\s]+", "", line).strip()
    cleaned = re.sub(r"[\-\*\•\#\s]+$", "", cleaned).strip()
    if not cleaned or len(cleaned) > 65:
        return None

    for canonical_name, pattern in SECTION_PATTERNS:
        if pattern.match(cleaned):
            return canonical_name
    return None


def _extract_keywords(text: str) -> List[str]:
    """Metin içinde geçen teknik anahtar kelimeleri tespit eder."""
    found: List[str] = []
    lower_text = text.lower()
    for kw in KNOWN_TECH_KEYWORDS:
        pattern = r"(?<![a-zA-Z0-9])" + re.escape(kw.lower()) + r"(?![a-zA-Z0-9])"
        if re.search(pattern, lower_text):
            found.append(kw)
    return found


def _parse_pdf_sync(pdf_bytes: bytes) -> List[PageText]:
    """
    Senkron pypdf okuma işlemi (`asyncio.to_thread` içinde çalıştırılır).
    Bozuk, şifreli veya metin içermeyen PDF'ler için ValueError yükseltir.
    """
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise RuntimeError(
            "PDF ayrıştırma için 'pypdf' kütüphanesi yüklü olmalıdır."
        ) from exc

    if len(pdf_bytes) > settings.MAX_RESUME_FILE_SIZE_MB * 1024 * 1024:
        raise ValueError("PDF boyut sınırını aşıyor.")
    if pdf_bytes and not pdf_bytes.startswith(b"%PDF-"):
        raise ValueError("Geçersiz PDF imzası.")
    if not pdf_bytes:
        raise ValueError("Yüklenen PDF dosyası boş.")

    try:
        reader = PdfReader(io.BytesIO(pdf_bytes))
    except Exception as exc:
        raise ValueError(f"Geçersiz veya bozuk PDF dosyası: {exc}") from exc

    if getattr(reader, "is_encrypted", False):
        try:
            decrypt_result = reader.decrypt("")
            if decrypt_result == 0:
                raise ValueError("Şifreli PDF dosyaları desteklenmemektedir.")
        except Exception as exc:
            raise ValueError(
                "Şifreli PDF dosyası açılamadı. Lütfen şifresiz bir PDF yükleyin."
            ) from exc

    if len(reader.pages) > 50:
        raise ValueError("PDF en fazla 50 sayfa olabilir.")
    if len(reader.pages) == 0:
        raise ValueError("PDF dosyasında hiçbir sayfa bulunamadı.")

    pages: List[PageText] = []
    for idx, page in enumerate(reader.pages, start=1):
        raw_page_text = page.extract_text() or ""
        cleaned_page_text = _normalize_text(raw_page_text)
        if cleaned_page_text:
            pages.append(PageText(page_number=idx, text=cleaned_page_text))

    if not pages:
        raise ValueError(
            "PDF içerisinden okunabilir metin çıkarılamadı (taranmış görüntü/OCR gerektiren PDF olabilir)."
        )

    return pages


async def extract_text_from_pdf_bytes(pdf_bytes: bytes) -> List[PageText]:
    """
    PDF byte dizisini event loop'u bloklamadan (`asyncio.to_thread`) sayfa sayfa metne dönüştürür.
    """
    return await asyncio.to_thread(_parse_pdf_sync, pdf_bytes)


def _split_section_into_windows(
    text: str,
    chunk_size: int,
    chunk_overlap: int,
) -> List[str]:
    """
    Bir bölüm altındaki metni cümle ve satır sınırlarını koruyarak
    `chunk_size` ve `chunk_overlap` ölçütlerine göre pencerelere böler.
    """
    cleaned = text.strip()
    if not cleaned:
        return []

    if len(cleaned) <= chunk_size:
        return [cleaned]

    # Önce satır sonları ve cümle bitişlerine göre anlamlı birimlere ayır
    units: List[str] = []
    for line in cleaned.split("\n"):
        line_str = line.strip()
        if not line_str:
            continue
        if len(line_str) <= chunk_size:
            units.append(line_str)
        else:
            sentences = re.split(r"(?<=[.!?])\s+", line_str)
            for sentence in sentences:
                sentence = sentence.strip()
                if not sentence:
                    continue
                if len(sentence) <= chunk_size:
                    units.append(sentence)
                else:
                    # Çok uzun tekil cümleleri kelime sınırlarından böl
                    step = max(1, chunk_size - chunk_overlap)
                    for i in range(0, len(sentence), step):
                        units.append(sentence[i : i + chunk_size].strip())

    chunks: List[str] = []
    current_units: List[str] = []
    current_len = 0

    for unit in units:
        unit_len = len(unit)
        sep_len = 1 if current_units else 0

        if current_len + sep_len + unit_len <= chunk_size:
            current_units.append(unit)
            current_len += sep_len + unit_len
        else:
            if current_units:
                chunks.append("\n".join(current_units))

            # Overlap (örtüşme) için son birimlerden chunk_overlap kadarını koru
            overlap_units: List[str] = []
            overlap_len = 0
            if chunk_overlap > 0:
                for prev_unit in reversed(current_units):
                    add_len = len(prev_unit) + (1 if overlap_units else 0)
                    if overlap_len + add_len <= chunk_overlap:
                        overlap_units.insert(0, prev_unit)
                        overlap_len += add_len
                    else:
                        break

            current_units = overlap_units + [unit]
            current_len = sum(len(u) for u in current_units) + max(
                0, len(current_units) - 1
            )

    if current_units:
        chunks.append("\n".join(current_units))

    return chunks


async def chunk_resume_text(
    pages: List[PageText],
    filename: str = "resume.pdf",
    chunk_size: Optional[int] = None,
    chunk_overlap: Optional[int] = None,
) -> List[ResumeChunk]:
    """
    Sayfa metinlerini özgeçmiş bölüm başlıklarına (`Summary`, `Experience`, `Education`, `Skills`, `Projects` vb.)
    göre mantıksal bölümlere ayırır ve her bölümü cümle/paragraf sınırlarını bozmadan parçalara (`ResumeChunk`) böler.
    """
    effective_chunk_size = max(150, chunk_size or settings.CHUNK_SIZE)
    effective_overlap = max(
        0, min(chunk_overlap if chunk_overlap is not None else settings.CHUNK_OVERLAP, effective_chunk_size // 2)
    )

    def _process_sync() -> List[ResumeChunk]:
        # (section_name, page_number, lines)
        sections: List[Tuple[str, int, List[str]]] = []
        current_section = "Profile & Header"
        current_page = pages[0].page_number if pages else 1
        current_lines: List[str] = []

        for page in pages:
            for raw_line in page.text.split("\n"):
                line = raw_line.strip()
                if not line:
                    continue

                detected = _detect_section_header(line)
                if detected is not None:
                    if current_lines:
                        sections.append(
                            (current_section, current_page, current_lines)
                        )
                    current_section = detected
                    current_page = page.page_number
                    current_lines = []
                else:
                    if not current_lines:
                        current_page = page.page_number
                    current_lines.append(line)

        if current_lines:
            sections.append((current_section, current_page, current_lines))

        result_chunks: List[ResumeChunk] = []
        chunk_idx = 0

        for section_name, page_num, lines in sections:
            section_body = "\n".join(lines).strip()
            if not section_body:
                continue

            windows = _split_section_into_windows(
                text=section_body,
                chunk_size=effective_chunk_size,
                chunk_overlap=effective_overlap,
            )

            for window_text in windows:
                keywords = _extract_keywords(window_text)
                contextual_content = (
                    f"[Bölüm: {section_name} | Sayfa: {page_num}]\n{window_text}"
                )
                metadata: Dict[str, Any] = {
                    "section": section_name,
                    "page_number": page_num,
                    "chunk_index": chunk_idx,
                    "char_count": len(window_text),
                    "filename": filename,
                    "detected_keywords": keywords,
                }
                result_chunks.append(
                    ResumeChunk(
                        chunk_index=chunk_idx,
                        section=section_name,
                        page_number=page_num,
                        content=contextual_content,
                        raw_text=window_text,
                        metadata_json=metadata,
                    )
                )
                chunk_idx += 1

        return result_chunks

    return await asyncio.to_thread(_process_sync)


def extract_candidate_highlights(
    pages: List[PageText],
    chunks: List[ResumeChunk],
    filename: str = "resume.pdf",
) -> Dict[str, Any]:
    """
    Yüklenen özgeçmişten LangGraph `candidate_profile` state'ini beslemek üzere
    tespit edilen bölümleri, anahtar teknolojileri ve özet istatistikleri çıkarır.
    """
    full_text = "\n".join(p.text for p in pages)
    detected_sections: List[str] = []
    for c in chunks:
        if c.section not in detected_sections:
            detected_sections.append(c.section)

    all_keywords = _extract_keywords(full_text)

    summary_preview = ""
    for c in chunks:
        if c.section in ("Summary", "Profile & Header"):
            summary_preview = c.raw_text[:350]
            break
    if not summary_preview and chunks:
        summary_preview = chunks[0].raw_text[:350]

    return {
        "resume_filename": filename,
        "page_count": len(pages),
        "total_chunks": len(chunks),
        "total_characters": len(full_text),
        "detected_sections": detected_sections,
        "detected_skills": all_keywords,
        "summary_preview": summary_preview,
    }
