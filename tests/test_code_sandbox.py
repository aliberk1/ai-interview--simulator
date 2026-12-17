"""
Aşama 10 Testleri — Güvenli Canlı Kod Çalıştırma Sandbox'ı & Hazır Teknik Görevler.

Doğrulananlar:
1. GET /challenges: 4 hazır teknik görev ve Python/JavaScript başlangıç şablonları.
2. Başarılı Python çözümü -> 4/4 birim testi geçer (`status="passed"`).
3. Hatalı Python çözümü -> kısmi/başarısız test detayı (expected vs actual, `status="failed"`).
4. JavaScript çözümü (Node mevcutsa) -> 4/4 birim testi geçer.
5. Güvenlik duvarı: `import os`, `subprocess`, `open()`, `eval()`, `require('child_process')`
   alt süreç başlatılmadan engellenir (`status="blocked"`).
6. Zaman aşımı koruması: sonsuz döngü (`while True: pass`) sert timeout ile öldürülür (`timed_out=True`).
7. Ortam izolasyonu: `.env` içindeki gizli anahtarlar sandbox alt sürecine sızmaz.
8. REST `/{session_id}/code/run` + WebSocket `code_submission` (otomatik test koşumu +
   `code_execution_result`) + LangGraph System Prompt / fallback + Scorecard entegrasyonu.
"""

import asyncio
import os
import shutil
import sys
import uuid
from pathlib import Path
from typing import Any, Dict
from unittest.mock import patch

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from langchain_core.messages import AIMessage, HumanMessage

from agents.graph import (
    _build_interviewer_system_prompt,
    _generate_context_aware_fallback_response,
)
from agents.state import InterviewStage, create_initial_state
from config import settings
from db import rag
from db.session import close_db, init_db
from routers.interview import (
    CodeRunRequest,
    get_coding_challenges_catalog,
    interview_websocket_endpoint,
    run_session_code_sandbox,
)
from services.code_sandbox_service import CODING_CHALLENGES, execute_code_sandboxed
from services.evaluation_service import generate_interview_evaluation
from tests.test_interrupt_flow import MockAsyncWebSocket


async def run_stage10_tests() -> None:
    orig_emb = settings.EMBEDDING_PROVIDER
    orig_llm = settings.LLM_PROVIDER
    settings.EMBEDDING_PROVIDER = "local"
    settings.LLM_PROVIDER = "mock"
    rag.reset_embedding_runtime_caches()

    try:
        # ---------------------------------------------------------------------
        # 1. Hazır Görev Kataloğu
        # ---------------------------------------------------------------------
        catalog = await get_coding_challenges_catalog()
        assert catalog["total"] == 4
        ids = {c["id"] for c in catalog["challenges"]}
        assert {
            "sliding_window_rate_limiter",
            "lru_cache_o1",
            "rag_top_k_cosine",
            "idempotent_event_dedup",
        } == ids

        # ---------------------------------------------------------------------
        # 2. Python Başarılı & Hatalı Birim Test Koşumları
        # ---------------------------------------------------------------------
        starter_py = CODING_CHALLENGES["sliding_window_rate_limiter"]["starter_code"]["python"]
        res_pass = await execute_code_sandboxed(
            code=starter_py,
            language="python",
            challenge_id="sliding_window_rate_limiter",
        )
        assert res_pass["status"] == "passed", res_pass
        assert res_pass["tests_total"] == 4 and res_pass["tests_passed"] == 4

        buggy_py = (
            "class RateLimiter:\n"
            "    def __init__(self, limit, window_sec):\n"
            "        self.limit = limit\n"
            "        self.counts = {}\n"
            "    def allow(self, user_id, timestamp):\n"
            "        self.counts[user_id] = self.counts.get(user_id, 0) + 1\n"
            "        return self.counts[user_id] <= self.limit\n"
        )
        res_fail = await execute_code_sandboxed(
            code=buggy_py,
            language="python",
            challenge_id="sliding_window_rate_limiter",
        )
        assert res_fail["status"] == "failed", res_fail
        assert res_fail["tests_total"] == 4 and res_fail["tests_passed"] < 4
        failed_names = {t["name"] for t in res_fail["test_results"] if not t["passed"]}
        assert "sliding_window_expiry" in failed_names

        # ---------------------------------------------------------------------
        # 3. JavaScript (Node.js) Test Koşumu
        # ---------------------------------------------------------------------
        if shutil.which("node"):
            starter_js = CODING_CHALLENGES["lru_cache_o1"]["starter_code"]["javascript"]
            res_js = await execute_code_sandboxed(
                code=starter_js,
                language="javascript",
                challenge_id="lru_cache_o1",
            )
            assert res_js["status"] == "passed", res_js
            assert res_js["tests_passed"] == 4 and res_js["tests_total"] == 4

        # ---------------------------------------------------------------------
        # 4. Güvenlik Denetimi (AST / Pattern Engeli)
        # ---------------------------------------------------------------------
        for dangerous_py in (
            "import os\nprint(os.listdir('.'))",
            "import subprocess\nsubprocess.run(['echo', 'hi'])",
            "f = open('secret.txt')\nprint(f.read())",
            "eval('1 + 1')",
            "x = ().__class__.__bases__[0].__subclasses__()",
        ):
            blocked = await execute_code_sandboxed(code=dangerous_py, language="python")
            assert blocked["status"] == "blocked", f"Engellenmeliydi: {dangerous_py} -> {blocked}"
            assert blocked["blocked_reason"]

        blocked_js = await execute_code_sandboxed(
            code="const cp = require('child_process'); cp.execSync('whoami');",
            language="javascript",
        )
        assert blocked_js["status"] == "blocked", blocked_js

        # ---------------------------------------------------------------------
        # 5. Zaman Aşımı (Sonsuz Döngü Koruması)
        # ---------------------------------------------------------------------
        res_timeout = await execute_code_sandboxed(
            code="while True:\n    pass\n",
            language="python",
            timeout_seconds=0.6,
        )
        assert res_timeout["status"] == "timeout", res_timeout
        assert res_timeout["timed_out"] is True

        # ---------------------------------------------------------------------
        # 6. Ortam İzolasyonu (Gizli Anahtarlar Alt Sürece Sızmamalı)
        # ---------------------------------------------------------------------
        os.environ["SANDBOX_FAKE_SECRET_TOKEN"] = "TOP_SECRET_SHOULD_NOT_LEAK"
        try:
            # `os` engelli olduğundan `env` doğrudan okunamaz; ama minimal env kontrolü doğrudan doğrulanır
            from services.code_sandbox_service import _build_safe_subprocess_env

            safe_env = _build_safe_subprocess_env()
            assert "SANDBOX_FAKE_SECRET_TOKEN" not in safe_env
            assert "GEMINI_API_KEY" not in safe_env
            assert "ELEVENLABS_API_KEY" not in safe_env
        finally:
            os.environ.pop("SANDBOX_FAKE_SECRET_TOKEN", None)

        # ---------------------------------------------------------------------
        # 7. REST /code/run + WS code_submission + LangGraph Prompt & Scorecard
        # ---------------------------------------------------------------------
        await init_db()
        ws_sid = str(uuid.uuid4())
        rest_run = await run_session_code_sandbox(
            session_id=ws_sid,
            payload=CodeRunRequest(
                code=CODING_CHALLENGES["rag_top_k_cosine"]["starter_code"]["python"],
                language="python",
                challenge_id="rag_top_k_cosine",
            ),
        )
        assert rest_run["status"] == "passed"
        assert rest_run["tests_passed"] == 4

        mock_ws = MockAsyncWebSocket()
        ws_task = asyncio.create_task(
            interview_websocket_endpoint(websocket=mock_ws, session_id=ws_sid)
        )
        try:
            connected = await mock_ws.client_receive_json(timeout=5.0)
            assert connected["type"] == "session_connected"

            await mock_ws.client_send_json(
                {
                    "type": "code_submission",
                    "language": "python",
                    "challenge_id": "sliding_window_rate_limiter",
                    "code": buggy_py,
                    "notes": "İlk taslak",
                    "run_tests": True,
                }
            )
            exec_ev: Dict[str, Any] = {}
            turn_complete: Dict[str, Any] = {}
            while not turn_complete:
                ev = await mock_ws.client_receive_json(timeout=15.0)
                if ev.get("type") == "code_execution_result":
                    exec_ev = ev
                elif ev.get("type") == "interviewer_turn_complete":
                    turn_complete = ev

            assert exec_ev.get("status") == "failed"
            assert exec_ev.get("tests_total") == 4
            assert "sliding_window_expiry" in (turn_complete.get("text") or "") or "testten geçti" in (
                turn_complete.get("text") or ""
            )
        finally:
            await mock_ws.client_close()
            try:
                await asyncio.wait_for(ws_task, timeout=5.0)
            except Exception:
                ws_task.cancel()

        # System Prompt + Scorecard
        state = create_initial_state(
            session_id="sandbox-eval-1",
            candidate_name="Can Özdemir",
            role_title="Senior Backend Engineer",
            candidate_profile={
                "latest_code_submission": {
                    "language": "python",
                    "code": starter_py,
                    "notes": "O(1) amortize sliding window",
                    "execution_result": res_pass,
                },
                "latest_code_execution": res_pass,
            },
        )
        prompt = _build_interviewer_system_prompt(state, InterviewStage.TECHNICAL_DEEP_DIVE.value)
        assert "4/4 geçti" in prompt
        assert "Sandbox Çalıştırma Özeti" in prompt

        state["messages"] = [
            HumanMessage(content="[CANLI KOD GÖNDERİMİ - python | 16 satır]\n" + starter_py),
        ]
        fb = _generate_context_aware_fallback_response(state, InterviewStage.TECHNICAL_DEEP_DIVE.value)
        assert "4/4 birim testinin tamamını geçti" in fb

        state["messages"].append(AIMessage(content=fb))
        state["turn_count"] = 1
        report = await generate_interview_evaluation(state)
        assert report["code_execution_summary"] is not None
        assert report["code_execution_summary"]["tests_passed"] == 4
        assert "Canlı Kodlama Sandbox Sonucu" in report["markdown_report"]

    finally:
        settings.EMBEDDING_PROVIDER = orig_emb
        settings.LLM_PROVIDER = orig_llm
        rag.reset_embedding_runtime_caches()
        await close_db()


def test_code_sandbox() -> None:
    asyncio.run(run_stage10_tests())


def test_code_sandbox_windows_selector_fallback() -> None:
    async def check_fallback() -> None:
        with patch(
            "services.code_sandbox_service.asyncio.create_subprocess_exec",
            side_effect=NotImplementedError,
        ):
            result = await execute_code_sandboxed(
                code='print("selector loop works")',
                language="python",
                timeout_seconds=1.0,
            )
            assert result["status"] == "passed", result
            assert "selector loop works" in result["stdout"]

            timeout_result = await execute_code_sandboxed(
                code="while True: pass",
                language="python",
                timeout_seconds=0.5,
            )
            assert timeout_result["status"] == "timeout", timeout_result

    asyncio.run(check_fallback())


if __name__ == "__main__":
    print("=" * 84)
    print("AŞAMA 10 — GÜVENLİ CANLI KOD ÇALIŞTIRMA SANDBOX'I & GÖREV TESTLERİ")
    print("=" * 84)
    test_code_sandbox()
    test_code_sandbox_windows_selector_fallback()
    print("  [PASS] 4 hazır teknik görev kataloğu + Python & JS birim test koşumları")
    print("  [PASS] Statik AST/Pattern güvenlik engeli + sonsuz döngü timeout + ortam izolasyonu")
    print("  [PASS] REST /challenges & /code/run + WS code_execution_result + Prompt & Scorecard")
    print("=" * 84)
    print("[SONUÇ: AŞAMA 10 TÜM TESTLER BAŞARILI]")
    print("=" * 84)


def test_container_limits_and_timeout(monkeypatch):
    import subprocess
    from services import code_sandbox_service as service

    calls = []

    def run(cmd, **kwargs):
        calls.append(cmd)
        if "run" in cmd:
            assert kwargs["input"] == b"print(1)"
            raise subprocess.TimeoutExpired(cmd, 1)

    monkeypatch.setattr(service.subprocess, "run", run)
    assert service._run_docker("python", "print(1)", 1)[-1]
    command = calls[0]
    required = {"--network=none", "--memory=128m", "--cpus=0.5", "--read-only",
                "--pids-limit=32", "--cap-drop=ALL", "--security-opt=no-new-privileges"}
    assert required.issubset(command)
    assert "print(1)" not in command
    assert calls[1] == ["docker", "rm", "-f", command[command.index("--name") + 1]]


async def test_strict_docker_never_falls_back(monkeypatch):
    from services import code_sandbox_service as service

    monkeypatch.setattr(service, "_docker_ready", lambda: False)
    monkeypatch.setattr(service.settings, "SANDBOX_RUNTIME", "docker")
    monkeypatch.setattr(service.settings, "SANDBOX_STRICT_DOCKER", True)
    assert (await service.execute_code_sandboxed("print(1)"))["status"] == "blocked"
    monkeypatch.setattr(service.settings, "SANDBOX_STRICT_DOCKER", False)
    monkeypatch.setattr(service.settings, "APP_ENV", "production")
    assert (await service.execute_code_sandboxed("print(1)"))["status"] == "blocked"
    monkeypatch.setattr(service.settings, "APP_ENV", "development")
    assert (await service.execute_code_sandboxed("print(1)"))["stdout"].strip() == "1"
