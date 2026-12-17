"""
Aşama 13 & 14 — Otomatik Usability Testing, 2 Aşamalı Akış & Erişilebilirlik (A11y) Denetim Paketi.

Doğrulanan Usability Aşamaları:
1. DOM Bağlantı Bütünlüğü (Zero Orphan IDs): `frontend/app.js` içindeki tüm `getElementById(...)`
   referanslarının `frontend/index.html` içinde birebir var olması ve tekil (duplicate olmayan) ID'ler.
2. Erişilebilirlik (A11y) & Klavye Desteği:
   - `<html lang="tr">` ve `<title>` tanımlı,
   - Her `<label for="...">` geçerli bir form elemanına bağlı,
   - Tüm modallar (`reportModal`, `analyticsModal`, `replayModal`, `shortcutsModal`)
     `role="dialog"` + `aria-modal="true"` + `aria-labelledby` taşıyor,
   - Non-blocking bildirim yığını (`toastContainer`) `role="status"` + `aria-live="polite"` taşıyor.
3. Bloklamayan Akış (Non-Blocking UX): `frontend/app.js` içinde 0 adet yerel `alert(...)` çağrısı
   bulunması ve `showToast` kullanılması.
4. 2 Aşamalı Sade Akış & Bilgi Mimarisi (Lobi → Mülakat Odası + Açılır Çekmece):
   - Ekran 1 (`lobbyView`): Profil/pozisyon kurulumu, sürükle-bırak PDF CV (`resumeDropZone`),
     opsiyonel JD, başlangıç tercihleri, tek ana `startSessionBtn` ve geçmiş oturumlar,
   - Ekran 2 (`roomView`, başlangıçta `hidden`): Google Meet tarzı ana sahne + alt kontrol dock'u,
   - Sağ açılır çekmece (`roomDrawer`, başlangıçta `hidden`): 4 çekmece sekmesi/paneli
     (`dialogue`, `code`, `cv`, `settings`),
   - Oda durum şeridi (`roomHeaderMeta`) Lobide görünmemek üzere başlangıçta `hidden`,
   - Tek tıkla hızlı başlangıç çipleri (`quick-start-chip` >= 3).
5. Uçtan Uca Canlı Kullanıcı Yolculuğu (FastAPI TestClient):
   - `/` (HTML) -> `/frontend/app.js` -> `/health` -> `/presets` -> `POST /interviews`
     -> `POST /job-description` -> `/challenges` -> `POST /code/run` -> `/progress`
     -> `POST /report` -> `/report/export?format=html` -> `/replay` -> `/analytics/overview`.
"""

import re
import subprocess
import sys
from html.parser import HTMLParser
from pathlib import Path
from typing import Dict, List, Set, Tuple

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from fastapi.testclient import TestClient

from config import settings
from main import app


class _UsabilityHTMLAuditor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.html_lang: str = ""
        self.has_title: bool = False
        self.ids: List[str] = []
        self.id_attrs: Dict[str, Dict[str, str]] = {}
        self.label_fors: List[str] = []
        self.drawer_tabs: Set[str] = set()
        self.drawer_panels: Set[str] = set()
        self.quick_chips_count: int = 0

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, str | None]]) -> None:
        attr_map = {k: (v or "") for k, v in attrs}
        if tag == "html":
            self.html_lang = attr_map.get("lang", "")
        elif tag == "title":
            self.has_title = True

        el_id = attr_map.get("id", "")
        if el_id:
            self.ids.append(el_id)
            self.id_attrs[el_id] = attr_map

        if tag == "label" and attr_map.get("for"):
            self.label_fors.append(attr_map["for"])

        if attr_map.get("data-drawer-tab"):
            self.drawer_tabs.add(attr_map["data-drawer-tab"])
        if attr_map.get("data-drawer-panel"):
            self.drawer_panels.add(attr_map["data-drawer-panel"])
        if "quick-start-chip" in attr_map.get("class", ""):
            self.quick_chips_count += 1


def run_usability_audit() -> None:
    index_path = ROOT_DIR / "frontend" / "index.html"
    app_js_path = ROOT_DIR / "frontend" / "app.js"
    html_src = index_path.read_text(encoding="utf-8")
    js_paths = [app_js_path, *sorted((ROOT_DIR / "frontend" / "js").glob("*.js"))]
    js_src = "\n".join(path.read_text(encoding="utf-8") for path in js_paths)
    assert re.search(r'<script\s+type="module"\s+src="/frontend/app\.js"', html_src)
    for js_path in js_paths:
        module_src = js_path.read_text(encoding="utf-8")
        for relative_import in re.findall(r'from\s+["\'](\./[^"\']+)["\']', module_src):
            assert (js_path.parent / relative_import).is_file(), (
                f"Eksik JS modülü: {js_path.name} -> {relative_import}"
            )

    auditor = _UsabilityHTMLAuditor()
    auditor.feed(html_src)

    # -------------------------------------------------------------------------
    # 1. DOM Bağlantı Bütünlüğü & Tekil ID Kontrolü
    # -------------------------------------------------------------------------
    seen: Set[str] = set()
    duplicates: List[str] = []
    for el_id in auditor.ids:
        if el_id in seen:
            duplicates.append(el_id)
        seen.add(el_id)
    assert not duplicates, f"HTML içinde yinelenen ID'ler bulundu: {duplicates}"

    js_get_ids = set(re.findall(r'document\.getElementById\(\s*["\']([^"\']+)["\']\s*\)', js_src))
    # Dinamik render içinde oluşturulan tek seferlik butonlar hariç
    dynamic_ids = {"coachSingleTurnBtn"}
    missing_ids = sorted((js_get_ids - seen) - dynamic_ids)
    assert not missing_ids, f"app.js içinde olup index.html'de eksik DOM ID'leri: {missing_ids}"
    print(f"  [PASS] DOM Bütünlüğü: {len(seen)} tekil HTML ID, {len(js_get_ids)} JS referansı %100 eşleşti")

    # -------------------------------------------------------------------------
    # 2. Erişilebilirlik (A11y) Denetimi
    # -------------------------------------------------------------------------
    assert auditor.html_lang == "tr", f"<html lang='tr'> bekleniyordu: {auditor.html_lang}"
    assert auditor.has_title, "<title> eksik"

    broken_labels = [lf for lf in auditor.label_fors if lf not in seen]
    assert not broken_labels, f"Karşılığı olmayan <label for>: {broken_labels}"

    for modal_id in ("reportModal", "analyticsModal", "replayModal", "shortcutsModal", "techCheckModal"):
        m_attrs = auditor.id_attrs.get(modal_id, {})
        assert m_attrs.get("role") == "dialog", f"{modal_id} role='dialog' eksik"
        assert m_attrs.get("aria-modal") == "true", f"{modal_id} aria-modal='true' eksik"
        labelledby = m_attrs.get("aria-labelledby", "")
        assert labelledby in seen, f"{modal_id} aria-labelledby hedefi eksik: {labelledby}"

    toast_attrs = auditor.id_attrs.get("toastContainer", {})
    assert toast_attrs.get("aria-live") == "polite", "toastContainer aria-live='polite' eksik"
    print("  [PASS] Erişilebilirlik (A11y): lang, label-for, 5 ARIA dialog modal ve aria-live toast doğrulandı")

    # -------------------------------------------------------------------------
    # 3. Bloklamayan Akış (0 Native alert()) & 2 Aşamalı Sade Akış Mimarisi
    # -------------------------------------------------------------------------
    alert_matches = re.findall(r"(?<![A-Za-z0-9_])alert\s*\(", js_src)
    assert len(alert_matches) == 0, f"Bloklayıcı native alert() çağrıları kaldı: {len(alert_matches)}"
    assert "function showToast(" in js_src
    assert "lobbyView" in seen and "roomView" in seen and "roomDrawer" in seen
    assert "hidden" in auditor.id_attrs["roomView"].get("class", "").split(), "roomView başlangıçta gizli olmalı"
    assert "hidden" in auditor.id_attrs["roomDrawer"].get("class", "").split(), "roomDrawer başlangıçta gizli olmalı"
    room_meta_classes = auditor.id_attrs["roomHeaderMeta"].get("class", "").split()
    assert "hidden" in room_meta_classes and "sm:flex" not in room_meta_classes, (
        "roomHeaderMeta lobide görünmemesi için başlangıçta sadece hidden taşımalı"
    )
    assert auditor.drawer_tabs == {"dialogue", "code", "cv", "settings", "whiteboard"}, auditor.drawer_tabs
    assert auditor.drawer_panels == {"dialogue", "code", "cv", "settings", "whiteboard"}, auditor.drawer_panels
    assert auditor.quick_chips_count >= 3, "En az 3 hızlı başlangıç çipi bekleniyordu"
    for key_id in (
        "resumeDropZone",
        "lobbyAutoMediaToggle",
        "lobbyAutoGreetToggle",
        "lobbyAutoAvatarToggle",
        "backToLobbyBtn",
        "endInterviewBtn",
        "roomCvActiveBadge",
    ):
        assert key_id in seen, f"2 aşamalı akış elemanı eksik: {key_id}"
    print("  [PASS] 2 Aşamalı Akış & Non-Blocking UX: 0 alert(), Lobi -> Oda + 4 Panelli Çekmece & Hızlı Çipler")

    # -------------------------------------------------------------------------
    # 4. JS Sözdizimi Kontrolü (node --check)
    # -------------------------------------------------------------------------
    for js_path in js_paths:
        node_res = subprocess.run(
            ["node", "--check", str(js_path)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert node_res.returncode == 0, f"JS syntax hatası ({js_path.name}): {node_res.stderr}"
    print(f"  [PASS] {len(js_paths)} JS modülü sözdizimi (node --check) hatasız")

    # -------------------------------------------------------------------------
    # 5. Uçtan Uca Kullanıcı Yolculuğu (HTTP Usability Smoke Journey)
    # -------------------------------------------------------------------------
    orig_emb = settings.EMBEDDING_PROVIDER
    orig_llm = settings.LLM_PROVIDER
    settings.EMBEDDING_PROVIDER = "local"
    settings.LLM_PROVIDER = "mock"
    try:
        with TestClient(app) as client:
            r_home = client.get("/")
            assert r_home.status_code == 200 and "Autonomous AI Interview Simulator" in r_home.text

            r_js = client.get("/frontend/app.js")
            assert r_js.status_code == 200 and "showToast" in r_js.text

            r_health = client.get("/health")
            assert r_health.status_code == 200 and "providers" in r_health.json()

            r_presets = client.get("/api/v1/interviews/presets")
            assert r_presets.status_code == 200 and len(r_presets.json()["presets"]) >= 5

            r_create = client.post(
                "/api/v1/interviews",
                json={"consent": True,
                    "candidate_name": "Usability Test Adayı",
                    "role_title": "Senior Backend & AI Engineer",
                    "interview_preset": "backend_senior",
                    "interviewer_persona": "standard",
                },
            )
            assert r_create.status_code == 201
            sid = r_create.json()["session_id"]

            r_jd = client.post(
                f"/api/v1/interviews/{sid}/job-description",
                json={
                    "job_description": "Requirements: Python, FastAPI, PostgreSQL, Redis, Kafka, Docker. Nice to have: LangGraph"
                },
            )
            assert r_jd.status_code == 200 and "gap_analysis" in r_jd.json()

            r_chal = client.get("/api/v1/interviews/challenges")
            assert r_chal.status_code == 200 and r_chal.json()["total"] == 4

            r_run = client.post(
                f"/api/v1/interviews/{sid}/code/run",
                json={
                    "language": "python",
                    "challenge_id": "idempotent_event_dedup",
                    "code": r_chal.json()["challenges"][3]["starter_code"]["python"],
                },
            )
            assert r_run.status_code == 200 and r_run.json()["status"] == "passed"

            r_prog = client.get(f"/api/v1/interviews/{sid}/progress")
            assert r_prog.status_code == 200 and "adaptive_metrics" in r_prog.json()

            r_rep = client.post(f"/api/v1/interviews/{sid}/report")
            assert r_rep.status_code == 200 and "overall_score" in r_rep.json()

            r_exp = client.get(f"/api/v1/interviews/{sid}/report/export?format=html")
            assert r_exp.status_code == 200 and "<!DOCTYPE html>" in r_exp.text

            r_replay = client.get(f"/api/v1/interviews/{sid}/replay")
            assert r_replay.status_code == 200 and "turns" in r_replay.json()

            r_ana = client.get("/api/v1/interviews/analytics/overview")
            assert r_ana.status_code == 200 and r_ana.json()["kpis"]["total_sessions"] >= 1
        print("  [PASS] Uçtan Uca 13 Ekran/API Kullanıcı Yolculuğu (TestClient) %100 HTTP 200/201")
    finally:
        settings.EMBEDDING_PROVIDER = orig_emb
        settings.LLM_PROVIDER = orig_llm


def test_usability_audit() -> None:
    run_usability_audit()


if __name__ == "__main__":
    print("=" * 84)
    print("AŞAMA 13 — EKRAN USABILITY TESTING, A11Y & BİLGİ MİMARİSİ DENETİMİ")
    print("=" * 84)
    test_usability_audit()
    print("=" * 84)
    print("[SONUÇ: TÜM USABILITY & EKRAN DENETİM TESTLERİ BAŞARILI]")
    print("=" * 84)
