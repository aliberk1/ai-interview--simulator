import { API_BASE, state, dom } from './state.js';
import { showToast, logTelemetry, appendDialogueMessage, escapeHtml } from './room_ui.js';
import { createAndConnectSession, sendWsJson } from './ws.js';
import { ensurePlaybackAudioContext, captureAndStopInterviewerPlayback } from './audio_sync.js';

export async function submitCandidateCode() {
    ensurePlaybackAudioContext();
    const code = (dom.codeEditorTextarea ? dom.codeEditorTextarea.value : "").trim();
    if (!code) {
      showToast("Lütfen önce inceletmek istediğiniz kodu veya mimari taslağı yazın.", "warning");
      return;
    }

    if (!state.isConnected) {
      await createAndConnectSession();
      if (!state.isConnected) return;
    }

    const language = dom.codeLanguageSelect ? dom.codeLanguageSelect.value : "python";
    const notes = dom.codeNotesInput ? dom.codeNotesInput.value.trim() : "";
    const challengeId =
      (dom.codingChallengeSelect && dom.codingChallengeSelect.value) ||
      state.coding.selectedChallengeId ||
      null;

    if (state.isInterviewerSpeaking || state.sync.phase === "playing") {
      captureAndStopInterviewerPlayback("code_submission_barge_in");
    }

    appendDialogueMessage({
      role: "candidate",
      title: `💻 ${dom.candidateNameInput.value || "Aday"} (${language})`,
      text: `${code}${notes ? "\n\nNot: " + notes : ""}`,
      badge: challengeId ? `Görev: ${challengeId}` : "Canlı Kod",
    });

    sendWsJson({
      type: "code_submission",
      language,
      code,
      notes,
      challenge_id: challengeId,
      run_tests: Boolean(challengeId || language === "python" || language === "javascript"),
    });
    logTelemetry("OUT", "code_submission", `lang=${language} challenge=${challengeId || "-"} lines=${code.split("\n").length}`);
  }

export async function loadCodingChallenges() {
    if (!dom.codingChallengeSelect) return;
    try {
      const res = await fetch(`${API_BASE}/api/v1/interviews/challenges`);
      if (!res.ok) return;
      const data = await res.json();
      const list = data.challenges || [];
      if (list.length === 0) return;

      state.coding.challengesById = {};
      dom.codingChallengeSelect.innerHTML = `<option value="">📝 Serbest Kodlama (Görev Seçilmedi)</option>`;
      list.forEach((ch) => {
        state.coding.challengesById[ch.id] = ch;
        const opt = document.createElement("option");
        opt.value = ch.id;
        opt.textContent = `⚡ ${ch.title} (${(ch.difficulty || "mid").toUpperCase()})`;
        dom.codingChallengeSelect.appendChild(opt);
      });
    } catch (_) {}
  }

export function applySelectedChallengeTemplate() {
    if (!dom.codingChallengeSelect) return;
    const cid = dom.codingChallengeSelect.value || "";
    state.coding.selectedChallengeId = cid;
    const ch = state.coding.challengesById[cid];

    if (!ch) {
      if (dom.challengePromptBox) {
        dom.challengePromptBox.classList.add("hidden");
        dom.challengePromptBox.textContent = "";
      }
      return;
    }

    if (dom.challengePromptBox) {
      dom.challengePromptBox.classList.remove("hidden");
      dom.challengePromptBox.innerHTML = `<strong class="text-cyan-300">${escapeHtml(ch.title)}:</strong> ${escapeHtml(ch.description)}`;
    }

    const langRaw = (dom.codeLanguageSelect && dom.codeLanguageSelect.value) || "python";
    const starterLang = langRaw === "javascript" ? "javascript" : "python";
    if (ch.starter_code && ch.starter_code[starterLang] && dom.codeEditorTextarea) {
      dom.codeEditorTextarea.value = ch.starter_code[starterLang];
    }
    if (dom.codeExecutionOutputPanel) {
      dom.codeExecutionOutputPanel.classList.add("hidden");
    }
  }

export function renderCodeExecutionOutput(res) {
    if (!res || !dom.codeExecutionOutputPanel) return;
    state.coding.lastExecutionResult = res;
    dom.codeExecutionOutputPanel.classList.remove("hidden");

    const statusVal = res.status || "error";
    const badgeCls =
      statusVal === "passed"
        ? "bg-emerald-950 text-emerald-300 border-emerald-500/40"
        : statusVal === "failed"
        ? "bg-amber-950 text-amber-300 border-amber-500/40"
        : "bg-rose-950 text-rose-300 border-rose-500/40";

    if (dom.codeExecStatusBadge) {
      dom.codeExecStatusBadge.className = `text-[11px] font-bold font-mono px-2 py-0.5 rounded border ${badgeCls}`;
      dom.codeExecStatusBadge.textContent = res.summary || statusVal.toUpperCase();
    }
    if (dom.codeExecDurationLabel) {
      dom.codeExecDurationLabel.textContent = `${Number(res.duration_ms) || 0}ms • ${res.language || "python"}`;
    }

    if (dom.codeExecTestsContainer) {
      const tests = res.test_results || [];
      if (tests.length > 0) {
        dom.codeExecTestsContainer.innerHTML = tests
          .map((t) => {
            const ok = Boolean(t.passed);
            const rowCls = ok
              ? "bg-emerald-950/35 border-emerald-500/30 text-emerald-200"
              : "bg-rose-950/35 border-rose-500/35 text-rose-200";
            const detail = ok
              ? "PASS"
              : t.error
              ? t.error
              : `Beklenen: ${JSON.stringify(t.expected)} | Gelen: ${JSON.stringify(t.actual)}`;
            return `<div class="px-2 py-1 rounded-lg border text-[11px] flex items-center justify-between gap-2 ${rowCls}">
              <span class="font-mono font-semibold">${ok ? "✓" : "✗"} ${escapeHtml(t.name)}</span>
              <span class="text-[10px] opacity-90 truncate max-w-[60%]" title="${escapeHtml(detail)}">${escapeHtml(detail)}</span>
            </div>`;
          })
          .join("");
      } else {
        dom.codeExecTestsContainer.innerHTML = "";
      }
    }

    if (dom.codeExecConsoleOutput) {
      const consoleParts = [];
      if (res.stdout) consoleParts.push(`STDOUT:\n${res.stdout}`);
      if (res.stderr) consoleParts.push(`STDERR:\n${res.stderr}`);
      if (res.error_message && !res.stderr && !(res.test_results && res.test_results.length)) {
        consoleParts.push(`HATA:\n${res.error_message}`);
      }
      if (consoleParts.length > 0) {
        dom.codeExecConsoleOutput.textContent = consoleParts.join("\n\n");
        dom.codeExecConsoleOutput.classList.remove("hidden");
      } else {
        dom.codeExecConsoleOutput.classList.add("hidden");
      }
    }
  }

export async function runCodeInSandbox() {
    const code = (dom.codeEditorTextarea ? dom.codeEditorTextarea.value : "").trim();
    if (!code) {
      showToast("Lütfen çalıştırmak istediğiniz kodu yazın.", "warning");
      return;
    }
    if (!state.sessionId) {
      await createAndConnectSession();
      if (!state.sessionId) return;
    }

    const language = (dom.codeLanguageSelect && dom.codeLanguageSelect.value) || "python";
    const challengeId =
      (dom.codingChallengeSelect && dom.codingChallengeSelect.value) || null;

    if (dom.runCodeSandboxBtn) {
      dom.runCodeSandboxBtn.disabled = true;
      dom.runCodeSandboxBtn.textContent = "⏳ Çalıştırılıyor...";
    }

    try {
      const res = await fetch(`${API_BASE}/api/v1/interviews/${state.sessionId}/code/run`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          code,
          language,
          challenge_id: challengeId,
          timeout_seconds: 3.0,
        }),
      });
      if (!res.ok) {
        const errBody = await res.json().catch(() => ({}));
        throw new Error(errBody.detail || `HTTP ${res.status}`);
      }
      const data = await res.json();
      renderCodeExecutionOutput(data);
      logTelemetry("REST", "CODE_SANDBOX_RUN", `${data.status} | ${data.summary || ""}`);
    } catch (err) {
      logTelemetry("ERR", "CODE_SANDBOX_ERROR", err.message);
      showToast(`Sandbox Çalıştırma Hatası: ${err.message}`, "error");
    } finally {
      if (dom.runCodeSandboxBtn) {
        dom.runCodeSandboxBtn.disabled = false;
        dom.runCodeSandboxBtn.textContent = "▶ Çalıştır & Test Et";
      }
    }
  }
