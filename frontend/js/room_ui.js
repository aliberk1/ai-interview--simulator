import { API_BASE, state, dom } from './state.js';
import { createAndConnectSession, connectWebSocket, sendWsJson } from './ws.js';
import { ensurePlaybackAudioContext, freezeDialogueCardAsInterrupted, captureAndStopInterviewerPlayback } from './audio_sync.js';
import { toggleCameraAndMicrophone, triggerImmediateVadBargeIn } from './vad_stt.js';
import { connectLiveAvatar } from './liveavatar.js';

export function showToast(message, type = "info", durationMs = 4200) {
    if (!dom.toastContainer) return;
    const styles = {
      success: "bg-emerald-950/95 border-emerald-500/50 text-emerald-100",
      warning: "bg-amber-950/95 border-amber-500/50 text-amber-100",
      error: "bg-rose-950/95 border-rose-500/50 text-rose-100",
      info: "bg-slate-900/95 border-cyan-500/45 text-slate-100",
    };
    const icons = {
      success: "✓",
      warning: "!",
      error: "✕",
      info: "ℹ",
    };
    const toast = document.createElement("div");
    toast.className = `pointer-events-auto flex items-start justify-between gap-2.5 px-3.5 py-2.5 rounded-xl border shadow-xl text-xs backdrop-blur transition-opacity duration-200 ${styles[type] || styles.info}`;
    toast.innerHTML = `
      <div class="flex items-start gap-2">
        <span class="font-bold shrink-0">${icons[type] || icons.info}</span>
        <span class="leading-snug">${escapeHtml(message)}</span>
      </div>
      <button type="button" aria-label="Bildirimi kapat" class="text-slate-400 hover:text-white font-bold shrink-0 cursor-pointer">✕</button>
    `;
    const closeFn = () => {
      toast.style.opacity = "0";
      window.setTimeout(() => toast.remove(), 180);
    };
    toast.querySelector("button").addEventListener("click", closeFn);
    dom.toastContainer.appendChild(toast);
    while (dom.toastContainer.children.length > 4) {
      dom.toastContainer.removeChild(dom.toastContainer.firstChild);
    }
    if (durationMs > 0) {
      window.setTimeout(closeFn, durationMs);
    }
  }

export let telemetryEventCounter = 0;

export function resetTelemetryCounter() {
  telemetryEventCounter = 0;
}

export function logTelemetry(direction, eventType, detail = "") {
    const now = new Date();
    const timeStr = now.toTimeString().split(" ")[0] + "." + String(now.getMilliseconds()).padStart(3, "0");

    const row = document.createElement("div");
    row.className = "flex items-start gap-2 py-1 px-2 rounded bg-slate-950/80 border border-slate-800/70";

    let badgeColor = "text-cyan-400";
    if (direction === "OUT") badgeColor = "text-indigo-400";
    if (eventType.includes("interrupt") || eventType.includes("vad")) badgeColor = "text-amber-400 font-bold";
    if (eventType.includes("error")) badgeColor = "text-red-400 font-bold";

    row.innerHTML = `
      <span class="text-slate-500 shrink-0">${timeStr}</span>
      <span class="${badgeColor} shrink-0">[${direction}:${eventType}]</span>
      <span class="text-slate-300 break-all">${escapeHtml(detail)}</span>
    `;

    dom.telemetryLogContainer.prepend(row);
    while (dom.telemetryLogContainer.children.length > 80) {
      dom.telemetryLogContainer.removeChild(dom.telemetryLogContainer.lastChild);
    }
    telemetryEventCounter += 1;
    if (dom.telemetryCountBadge) {
      dom.telemetryCountBadge.textContent = String(Math.min(telemetryEventCounter, 999));
    }
  }

export function appendDialogueMessage({ role, title, text, badge = "", isInterrupted = false }) {
    const card = document.createElement("div");
    if (role === "candidate") {
      card.className = "p-3 rounded-xl bg-indigo-950/40 border border-indigo-500/30 text-slate-100";
    } else if (isInterrupted) {
      card.className = "p-3 rounded-xl bg-amber-950/35 border border-amber-500/40 text-amber-100";
    } else {
      card.className = "p-3 rounded-xl bg-slate-950/90 border border-slate-800 text-slate-200";
    }

    const badgeHtml = badge
      ? `<span class="text-[10px] px-2 py-0.5 rounded bg-slate-900 border border-slate-700 text-cyan-300 font-mono">${escapeHtml(badge)}</span>`
      : "";

    card.innerHTML = `
      <div class="flex items-center justify-between gap-2 mb-1">
        <span class="font-bold text-xs ${role === "candidate" ? "text-indigo-300" : isInterrupted ? "text-amber-300" : "text-cyan-300"}">
          ${escapeHtml(title)}
        </span>
        ${badgeHtml}
      </div>
      <p class="text-xs leading-relaxed whitespace-pre-wrap">${escapeHtml(text)}</p>
    `;

    dom.dialogueStreamContainer.appendChild(card);
    dom.dialogueStreamContainer.scrollTop = dom.dialogueStreamContainer.scrollHeight;
    return card;
  }

export function escapeHtml(str) {
    return String(str || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

export async function uploadResumePdf() {
    const file = dom.resumeFileInput.files && dom.resumeFileInput.files[0];
    if (!file) {
      showToast("Lütfen önce bir PDF özgeçmiş (.pdf) dosyası seçin.", "warning");
      return;
    }

    // Oturum henüz başlatılmadıysa otomatik başlat
    if (!state.sessionId) {
      await createAndConnectSession();
      if (!state.sessionId) return;
    }

    dom.uploadResumeBtn.disabled = true;
    dom.uploadResumeBtn.innerHTML = `<span>PDF Ayrıştırılıyor & pgvector'e Kaydediliyor...</span>`;
    dom.ragStatusText.textContent = "İşleniyor...";

    try {
      const formData = new FormData();
      formData.append("file", file);
      formData.append("replace_existing", "true");

      const res = await fetch(`${API_BASE}/api/v1/interviews/${state.sessionId}/resume/upload`, {
        method: "POST",
        body: formData,
      });

      if (!res.ok) {
        const errBody = await res.json().catch(() => ({}));
        throw new Error(errBody.detail || `HTTP ${res.status}`);
      }

      const data = await res.json();
      dom.ragChunkBadge.textContent = `${data.chunks_stored} Chunk`;
      dom.ragStatusText.textContent = `${data.filename} (${data.page_count} sayfa)`;
      dom.ragStatusText.className = "text-emerald-400 font-semibold";

      renderBadges(dom.detectedSectionsContainer, data.detected_sections, "bg-cyan-950 text-cyan-300 border-cyan-500/30");
      renderBadges(dom.detectedSkillsContainer, data.detected_skills, "bg-indigo-950 text-indigo-300 border-indigo-500/30");

      if (data.jd_gap_analysis) {
        renderJdGapAnalysis(data.jd_gap_analysis);
      }
      if (dom.roomCvActiveBadge) {
        dom.roomCvActiveBadge.classList.remove("hidden");
        dom.roomCvActiveBadge.classList.add("inline-flex");
      }
      if (dom.roomCvActiveLabel) {
        dom.roomCvActiveLabel.textContent = `CV Aktif (${data.chunks_stored} parça)`;
      }
      showToast(`CV yüklendi: ${data.filename} (${data.chunks_stored} parça)`, "success");

      logTelemetry(
        "REST",
        "RESUME_UPLOADED",
        `chunks=${data.chunks_stored} sections=[${(data.detected_sections || []).join(", ")}] skills=${(data.detected_skills || []).length}`
      );

      appendDialogueMessage({
        role: "system",
        title: "Özgeçmiş (CV) pgvector RAG Veritabanına Kaydedildi",
        text: `${data.filename} başarıyla ayrıştırıldı (${data.chunks_stored} semantik parça). Tespit edilen yetkinlikler: ${(data.detected_skills || []).slice(0, 12).join(", ") || "Genel"}.`,
        badge: "pgvector RAG",
      });
      return true;
    } catch (err) {
      dom.ragStatusText.textContent = "Yükleme Hatası";
      dom.ragStatusText.className = "text-red-400 font-semibold";
      logTelemetry("ERR", "RESUME_UPLOAD_ERROR", err.message);
      showToast(`CV Yükleme Hatası: ${err.message}`, "error");
      return false;
    } finally {
      dom.uploadResumeBtn.disabled = false;
      dom.uploadResumeBtn.innerHTML = `<span>Yükle / Güncelle</span>`;
    }
  }

export function renderBadges(container, items, colorClasses) {
    container.innerHTML = "";
    if (!items || items.length === 0) {
      container.innerHTML = `<span class="text-[11px] text-slate-500 italic">Tespit edilemedi</span>`;
      return;
    }
    items.forEach((item) => {
      const span = document.createElement("span");
      span.className = `text-[11px] px-2 py-0.5 rounded-md border font-medium ${colorClasses}`;
      span.textContent = item;
      container.appendChild(span);
    });
  }

export async function runRagSemanticSearch() {
    const query = dom.ragSearchInput.value.trim();
    if (!query) return;
    if (!state.sessionId) {
      showToast("Önce oturumu başlatın ve bir CV yükleyin.", "warning");
      return;
    }

    try {
      const res = await fetch(`${API_BASE}/api/v1/interviews/${state.sessionId}/rag/search`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ query, top_k: 3 }),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();

      logTelemetry("RAG", "SEMANTIC_SEARCH", `query="${query}" hits=${data.results_count}`);
      if (data.results && data.results.length > 0) {
        const preview = data.results
          .map((r, i) => `[#${i + 1} ${r.section || "CV"} | Skor: ${r.similarity ?? "-"}]\n${r.content.slice(0, 180)}...`)
          .join("\n\n");
        appendDialogueMessage({
          role: "system",
          title: `pgvector RAG Sonucu ("${query}")`,
          text: preview,
          badge: `${data.results_count} Eşleşme`,
        });
      } else {
        appendDialogueMessage({
          role: "system",
          title: `pgvector RAG Sonucu ("${query}")`,
          text: "Eşleşen özgeçmiş parçası bulunamadı. Önce PDF CV yüklediğinizden emin olun.",
          badge: "0 Eşleşme",
        });
      }
    } catch (err) {
      logTelemetry("ERR", "RAG_SEARCH_ERROR", err.message);
    }
  }

export async function sendCandidateText(asBargeIn = false) {
    ensurePlaybackAudioContext();
    const text = dom.candidateInputBox.value.trim();
    if (!text) {
      if (asBargeIn) {
        // Metin kutusu boşken "Söz Kes" butonuna basıldıysa saf interrupt sinyali gönder
        triggerImmediateVadBargeIn("manual_button_interrupt", state.currentRms);
      }
      return;
    }

    if (!state.isConnected) {
      await createAndConnectSession();
      if (!state.isConnected) return;
    }

    dom.candidateInputBox.value = "";
    if (dom.roomQuickChipsRow) dom.roomQuickChipsRow.classList.add("hidden");

    const isSpeakingNow =
      state.isInterviewerSpeaking || state.sync.phase === "playing" || state.sync.phase === "buffering";

    if (asBargeIn || isSpeakingNow) {
      const snapshot = captureAndStopInterviewerPlayback("text_barge_in");
      if (snapshot.wasSpeaking && !state.sync.interruptionCardRecorded) {
        freezeDialogueCardAsInterrupted(snapshot.spokenText);
      }

      appendDialogueMessage({
        role: "candidate",
        title: `${dom.candidateNameInput.value || "Aday"}`,
        text: text,
        badge: "Barge-In",
      });

      sendWsJson({
        type: "interrupt",
        text: text,
        turn_id: snapshot.turnId,
        client_spoken_text: snapshot.spokenText,
        playback_ms: snapshot.playbackMs,
      });
      logTelemetry(
        "OUT",
        "interrupt (with_barge_in_text)",
        `playback=${snapshot.playbackMs}ms text="${text}"`
      );
    } else {
      appendDialogueMessage({
        role: "candidate",
        title: `${dom.candidateNameInput.value || "Aday"}`,
        text: text,
        badge: "Yanıt",
      });

      sendWsJson({
        type: "candidate_input",
        text: text,
      });
      logTelemetry("OUT", "candidate_input", `"${text}"`);
    }
  }

export function updateResumeSelectionUI() {
    const file = dom.resumeFileInput && dom.resumeFileInput.files && dom.resumeFileInput.files[0];
    if (file) {
      if (dom.resumeFileNameLabel) {
        dom.resumeFileNameLabel.textContent = `${file.name} (${(file.size / 1024).toFixed(1)} KB)`;
        dom.resumeFileNameLabel.className = "text-sm font-semibold text-emerald-300";
      }
      if (dom.lobbyCvHint) {
        dom.lobbyCvHint.textContent = "Hazır • Mülakata Başla dediğinde otomatik olarak yüklenecek";
        dom.lobbyCvHint.className = "text-xs text-emerald-400/90";
      }
      if (dom.clearResumeFileBtn) dom.clearResumeFileBtn.classList.remove("hidden");
    } else {
      if (dom.resumeFileNameLabel) {
        dom.resumeFileNameLabel.textContent = "Dosya seç veya buraya sürükle";
        dom.resumeFileNameLabel.className = "text-sm font-medium text-slate-200";
      }
      if (dom.lobbyCvHint) {
        dom.lobbyCvHint.textContent = "PDF · En fazla 10 MB";
        dom.lobbyCvHint.className = "text-xs text-slate-500";
      }
      if (dom.clearResumeFileBtn) dom.clearResumeFileBtn.classList.add("hidden");
    }
  }

export async function refreshPastSessionsList() {
    if (!dom.pastSessionsList) return;
    try {
      const res = await fetch(`${API_BASE}/api/v1/interviews?limit=12`);
      if (!res.ok) return;
      const data = await res.json();
      const sessions = data.sessions || [];
      if (sessions.length === 0) {
        dom.pastSessionsList.innerHTML = `<p class="text-[11px] text-slate-500 italic">Henüz kayıtlı oturum yok.</p>`;
        return;
      }

      dom.pastSessionsList.innerHTML = "";
      sessions.forEach((s) => {
        const isCurrent = s.session_id === state.sessionId;
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = `w-full text-left p-2 rounded-xl border transition cursor-pointer ${
          isCurrent
            ? "bg-indigo-950/50 border-indigo-500/50 text-white"
            : "bg-slate-950/70 border-slate-800 hover:border-emerald-500/40 text-slate-300"
        }`;
        const scoreTag =
          typeof s.overall_score === "number"
            ? `<span class="text-[10px] px-1.5 py-0.5 rounded bg-emerald-950 text-emerald-300 border border-emerald-500/30 font-mono">${s.overall_score}/100</span>`
            : `<span class="text-[10px] px-1.5 py-0.5 rounded bg-slate-900 text-slate-400 font-mono">${s.turn_count || 0} tur</span>`;
        btn.innerHTML = `
          <div class="flex items-center justify-between gap-2">
            <span class="font-semibold truncate">${escapeHtml(s.candidate_name)}</span>
            ${scoreTag}
          </div>
          <div class="text-[10px] text-slate-400 truncate mt-0.5">${escapeHtml(s.role_title)} • ${escapeHtml(stageLabel(s.current_stage))}</div>
        `;
        btn.addEventListener("click", () => restorePastSession(s.session_id));
        dom.pastSessionsList.appendChild(btn);
      });
    } catch (_) {}
  }

export async function restorePastSession(sessionId) {
    ensurePlaybackAudioContext();
    try {
      const res = await fetch(`${API_BASE}/api/v1/interviews/${sessionId}/history`);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const hist = await res.json();

      state.sessionId = hist.session_id;
      state.currentStage = hist.current_stage || "introduction";
      state.turnCount = hist.turn_count || 0;
      state.interruptionCount = hist.interruption_count || 0;

      dom.sessionIdShort.textContent = state.sessionId.slice(0, 8) + "...";
      dom.candidateNameInput.value = hist.candidate_name || "Aday";
      dom.roleTitleInput.value = hist.role_title || "Senior Backend Developer";
      dom.candidateStageName.textContent = `${hist.candidate_name || "Aday"} (Aday)`;
      dom.currentStageBadge.textContent = stageLabel(state.currentStage);
      dom.turnCountBadge.textContent = String(state.turnCount);
      dom.interruptionCountBadge.textContent = String(state.interruptionCount);

      await connectWebSocket(state.sessionId);

      // Geçmiş diyalog mesajlarını ekrana geri yükle
      dom.dialogueStreamContainer.innerHTML = "";
      appendDialogueMessage({
        role: "system",
        title: "Oturum Geçmişi Geri Yüklendi",
        text: `${hist.candidate_name} (${hist.role_title}) oturumu ${hist.turn_count} tur ile geri yüklendi. Kaldığınız yerden devam edebilirsiniz.`,
        badge: state.currentStage,
      });

      (hist.messages || []).forEach((m) => {
        if (m.role === "candidate") {
          appendDialogueMessage({
            role: "candidate",
            title: `${hist.candidate_name}`,
            text: m.content,
            badge: "Geçmiş",
          });
        } else if (m.role === "interviewer") {
          appendDialogueMessage({
            role: "interviewer",
            title: "AI Mülakatçı",
            text: m.content,
            badge: "Geçmiş",
          });
        }
      });

      const prof = hist.candidate_profile || {};
      if (prof.detected_sections) {
        renderBadges(dom.detectedSectionsContainer, prof.detected_sections, "bg-cyan-950 text-cyan-300 border-cyan-500/30");
      }
      if (prof.detected_skills) {
        renderBadges(dom.detectedSkillsContainer, prof.detected_skills, "bg-indigo-950 text-indigo-300 border-indigo-500/30");
      }
      if (prof.interview_preset && dom.interviewPresetSelect) {
        state.interviewConfig.presetId = prof.interview_preset;
        dom.interviewPresetSelect.value = prof.interview_preset;
      }
      if (prof.interviewer_persona && dom.interviewerPersonaSelect) {
        state.interviewConfig.personaId = prof.interviewer_persona;
        dom.interviewerPersonaSelect.value = prof.interviewer_persona;
      }
      updatePresetHintUI();
      if (prof.job_description_text && dom.jobDescriptionInput) {
        dom.jobDescriptionInput.value = prof.job_description_text;
      }
      if (prof.jd_gap_analysis && prof.jd_gap_analysis.has_jd) {
        renderJdGapAnalysis(prof.jd_gap_analysis);
      }
      if (prof.adaptive_metrics) {
        renderAdaptiveProgress(prof.adaptive_metrics);
      }

      const hasRestoredCv = Boolean(
        (prof.detected_skills && prof.detected_skills.length > 0) ||
        (prof.detected_sections && prof.detected_sections.length > 0) ||
        prof.resume_filename
      );
      if (dom.roomCvActiveBadge) {
        dom.roomCvActiveBadge.classList.toggle("hidden", !hasRestoredCv);
        dom.roomCvActiveBadge.classList.toggle("inline-flex", hasRestoredCv);
      }
      if (dom.roomCvActiveLabel && hasRestoredCv) {
        dom.roomCvActiveLabel.textContent = prof.resume_filename ? `CV Aktif` : `CV Yüklü`;
      }
      if (dom.roomQuickChipsRow) {
        dom.roomQuickChipsRow.classList.toggle("hidden", (hist.turn_count || 0) > 0);
      }

      showRoomView();
      logTelemetry("REST", "SESSION_RESTORED", `session=${sessionId.slice(0, 8)} msgs=${(hist.messages || []).length}`);
      refreshPastSessionsList();
    } catch (err) {
      logTelemetry("ERR", "RESTORE_ERROR", err.message);
    }
  }

export function updatePresetHintUI() {
    if (!dom.presetDescriptionHint) return;
    const preset = state.interviewConfig.presetsById[state.interviewConfig.presetId];
    dom.presetDescriptionHint.textContent = preset?.description || '';
  }

export async function loadInterviewPresetsCatalog() {
    if (!dom.interviewPresetSelect || !dom.interviewerPersonaSelect) return;
    try {
      const res = await fetch(`${API_BASE}/api/v1/interviews/presets`);
      if (!res.ok) return;
      const data = await res.json();
      const presets = data.presets || [];
      const personas = data.personas || [];

      if (presets.length > 0) {
        state.interviewConfig.presetsById = {};
        dom.interviewPresetSelect.innerHTML = "";
        presets.forEach((p) => {
          state.interviewConfig.presetsById[p.id] = p;
          const opt = document.createElement("option");
          opt.value = p.id;
          opt.textContent = p.short_label || p.name;
          if (p.id === state.interviewConfig.presetId) opt.selected = true;
          dom.interviewPresetSelect.appendChild(opt);
        });
      }

      if (personas.length > 0) {
        state.interviewConfig.personasById = {};
        dom.interviewerPersonaSelect.innerHTML = "";
        personas.forEach((p) => {
          state.interviewConfig.personasById[p.id] = p;
          const opt = document.createElement("option");
          opt.value = p.id;
          opt.textContent = p.name;
          if (p.id === state.interviewConfig.personaId) opt.selected = true;
          dom.interviewerPersonaSelect.appendChild(opt);
        });
      }

      updatePresetHintUI();
    } catch (_) {
      updatePresetHintUI();
    }
  }

export async function syncInterviewConfigToServer() {
    const payload = {
      interview_preset: state.interviewConfig.presetId,
      interviewer_persona: state.interviewConfig.personaId,
      role_title: dom.roleTitleInput ? dom.roleTitleInput.value.trim() : null,
    };

    if (state.isConnected) {
      sendWsJson({
        type: "set_interview_config",
        ...payload,
      });
      return;
    }

    if (state.sessionId) {
      try {
        await fetch(`${API_BASE}/api/v1/interviews/${state.sessionId}/config`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        });
      } catch (_) {}
    }
  }

export function renderJdGapAnalysis(gap) {
    if (!gap || !dom.jdGapResultPanel) return;
    state.interviewConfig.latestGapAnalysis = gap;
    dom.jdGapResultPanel.classList.remove("hidden");

    const score = Math.max(0, Math.min(100, Number(gap.match_score) || 0));
    const level = gap.match_level || "-";

    if (dom.jdMatchScoreBadge) {
      dom.jdMatchScoreBadge.textContent = `%${score} ${level}`;
      dom.jdMatchScoreBadge.className =
        score >= 75
          ? "text-[11px] font-semibold px-2 py-0.5 rounded-full bg-emerald-950 text-emerald-300 border border-emerald-500/40 font-mono"
          : score >= 50
          ? "text-[11px] font-semibold px-2 py-0.5 rounded-full bg-amber-950 text-amber-300 border border-amber-500/40 font-mono"
          : "text-[11px] font-semibold px-2 py-0.5 rounded-full bg-rose-950 text-rose-300 border border-rose-500/40 font-mono";
    }
    if (dom.jdMatchLevelText) {
      dom.jdMatchLevelText.textContent = `%${score} • ${level}`;
    }
    if (dom.jdMatchProgressBar) {
      dom.jdMatchProgressBar.style.width = `${score}%`;
    }
    if (dom.jdGapSummaryText) {
      dom.jdGapSummaryText.textContent = gap.summary || "";
    }
    if (dom.jdMatchedSkillsContainer) {
      renderBadges(
        dom.jdMatchedSkillsContainer,
        gap.matched_skills || [],
        "bg-emerald-950 text-emerald-300 border-emerald-500/30"
      );
    }
    if (dom.jdMissingSkillsContainer) {
      const missing = gap.missing_must_have_skills || [];
      if (missing.length === 0) {
        dom.jdMissingSkillsContainer.innerHTML = `<span class="text-[11px] text-emerald-400 italic">Kritik eksik tespit edilmedi ✓</span>`;
      } else {
        renderBadges(
          dom.jdMissingSkillsContainer,
          missing,
          "bg-rose-950 text-rose-300 border-rose-500/35"
        );
      }
    }
    if (dom.jdProbeQuestionsWrapper && dom.jdProbeQuestionsList) {
      const qs = gap.probe_questions || [];
      if (qs.length > 0) {
        dom.jdProbeQuestionsWrapper.classList.remove("hidden");
        dom.jdProbeQuestionsList.innerHTML = qs
          .slice(0, 3)
          .map((q) => `<li class="p-1.5 rounded-lg bg-slate-950/70 border border-slate-800/80">• ${escapeHtml(q)}</li>`)
          .join("");
      } else {
        dom.jdProbeQuestionsWrapper.classList.add("hidden");
      }
    }
  }

export async function analyzeJobDescription() {
    const jdText = (dom.jobDescriptionInput ? dom.jobDescriptionInput.value : "").trim();
    if (jdText.length < 10) {
      showToast("Lütfen analiz için en az birkaç satırlık bir İş İlanı (JD) metni yapıştırın.", "warning");
      return;
    }

    if (!state.sessionId) {
      await createAndConnectSession();
      if (!state.sessionId) return;
    }

    if (dom.analyzeJdBtn) {
      dom.analyzeJdBtn.disabled = true;
      dom.analyzeJdBtn.innerHTML = `<span>İlan Analiz Ediliyor & pgvector'e Kaydediliyor...</span>`;
    }

    try {
      const res = await fetch(`${API_BASE}/api/v1/interviews/${state.sessionId}/job-description`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          job_description: jdText,
          title: dom.roleTitleInput ? dom.roleTitleInput.value.trim() : null,
          replace_existing: true,
        }),
      });
      if (!res.ok) {
        const errBody = await res.json().catch(() => ({}));
        throw new Error(errBody.detail || `HTTP ${res.status}`);
      }
      const data = await res.json();
      if (data.gap_analysis) {
        renderJdGapAnalysis(data.gap_analysis);
        showToast(`İş ilanı analiz edildi — CV uyumu %${data.gap_analysis.match_score}`, "success");
        appendDialogueMessage({
          role: "system",
          title: `İş İlanı (JD) Analizi Tamamlandı — %${data.gap_analysis.match_score} Uyum`,
          text: data.gap_analysis.summary || "İlan gereksinimleri pgvector'e kaydedildi.",
          badge: `${data.chunks_stored || 0} JD Chunk`,
        });
      }
      logTelemetry(
        "REST",
        "JD_ANALYZED",
        `chunks=${data.chunks_stored || 0} match=${data.gap_analysis ? data.gap_analysis.match_score : 0}%`
      );
    } catch (err) {
      logTelemetry("ERR", "JD_ANALYZE_ERROR", err.message);
      showToast(`İş İlanı Analiz Hatası: ${err.message}`, "error");
    } finally {
      if (dom.analyzeJdBtn) {
        dom.analyzeJdBtn.disabled = false;
        dom.analyzeJdBtn.innerHTML = `<span>İlanı Analiz Et</span>`;
      }
    }
  }

export function formatDurationMMSS(totalSec) {
    const mins = Math.floor(Math.max(0, totalSec) / 60);
    const secs = Math.floor(Math.max(0, totalSec) % 60);
    return `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
  }

export function startInterviewTimer(reset = false) {
    if (reset) {
      state.adaptive.timerElapsedSec = 0;
    }
    if (dom.interviewTimerBadge) {
      dom.interviewTimerBadge.textContent = formatDurationMMSS(state.adaptive.timerElapsedSec);
    }
    if (state.adaptive.timerIntervalId) return;
    state.adaptive.timerRunning = true;
    state.adaptive.timerIntervalId = window.setInterval(() => {
      if (state.adaptive.deadline) {
        const left = Math.max(0, Math.ceil((state.adaptive.deadline - Date.now()) / 1000));
        dom.remainingTime.textContent = left ? "Kalan " + formatDurationMMSS(left) : "Süre doldu";
        dom.remainingTime.style.color = left <= 60 ? "#fda4af" : left <= 180 ? "#fcd34d" : "#6ee7b7";
      }
      if (!state.adaptive.timerRunning) return;
      state.adaptive.timerElapsedSec += 1;
      if (dom.interviewTimerBadge) {
        dom.interviewTimerBadge.textContent = formatDurationMMSS(state.adaptive.timerElapsedSec);
      }
    }, 1000);
  }

export function toggleInterviewTimer() {
    if (!state.adaptive.timerIntervalId) {
      startInterviewTimer(false);
      return;
    }
    state.adaptive.timerRunning = !state.adaptive.timerRunning;
    if (dom.toggleTimerBtn) {
      dom.toggleTimerBtn.classList.toggle("text-amber-300", !state.adaptive.timerRunning);
      dom.toggleTimerBtn.classList.toggle("text-emerald-300", state.adaptive.timerRunning);
    }
  }

export function renderDirectorMove(directorPlan) {
    if (!directorPlan || typeof directorPlan !== "object") return;
    state.affect.lastDirectorPlan = directorPlan;
    if (dom.directorMoveBadge) {
      dom.directorMoveBadge.textContent = directorPlan.move_label_tr || directorPlan.tactical_move || "Dinamik";
    }
    if (dom.directorRationaleText && directorPlan.director_rationale) {
      const source = {
        llm_director_gemini: "Gemini",
        llm_director_openai: "OpenAI",
        deterministic_director: "Yerel plan",
        session: "Oturum kuralı",
      }[directorPlan.decided_by] || "Direktör";
      const turn = directorPlan.evidence_turn;
      dom.directorRationaleText.textContent = [
        source, turn ? `${turn}. tur` : "", directorPlan.director_rationale,
      ].filter(Boolean).join(" · ");
    }
  }

export function renderAdaptiveProgress(metrics) {
    if (!metrics) return;
    state.adaptive.metrics = metrics;
    state.adaptive.mode = metrics.difficulty_mode || "auto";
    state.adaptive.level = metrics.difficulty_level || "mid";

    const modeSuffix = state.adaptive.mode === "manual" ? "Kilit" : "Oto";
    if (dom.headerDifficultyBadge) {
      dom.headerDifficultyBadge.textContent = `${metrics.difficulty_badge || metrics.difficulty_label || "Mid"} (${modeSuffix})`;
    }
    if (dom.adaptiveDifficultySelect) {
      dom.adaptiveDifficultySelect.value =
        state.adaptive.mode === "manual" ? state.adaptive.level : "auto";
    }

    const lastDepth = Number(metrics.last_turn_depth_score) || 0;
    const avgDepth = Number(metrics.avg_depth_score) || 0;
    if (dom.depthScoreLabel) {
      dom.depthScoreLabel.textContent =
        lastDepth > 0
          ? `Son: ${lastDepth}/100 • Ort: ${avgDepth}/100`
          : `Derinlik: — / 100`;
    }
    if (dom.depthScoreBar) {
      dom.depthScoreBar.style.width = `${Math.max(0, Math.min(100, lastDepth))}%`;
    }
    if (dom.adaptationReasonText && metrics.adaptation_reason) {
      dom.adaptationReasonText.textContent = metrics.adaptation_reason;
    }

    if (dom.stageStepperContainer && metrics.stage_progress && Array.isArray(metrics.stage_progress.steps)) {
      dom.stageStepperContainer.innerHTML = metrics.stage_progress.steps
        .map((st) => {
          const cls =
            st.status === "completed"
              ? "bg-emerald-500/20 border-emerald-500/40 text-emerald-300 font-medium"
              : st.status === "active"
              ? "bg-cyan-500/25 border-cyan-400/60 text-cyan-200 font-bold"
              : "bg-slate-950 border-slate-800 text-slate-500";
          return `<div class="px-1 py-1 rounded border truncate ${cls}" title="${escapeHtml(st.id)}">${escapeHtml(st.label)}</div>`;
        })
        .join("");
    }

    const covPct = Math.max(0, Math.min(100, Number(metrics.coverage_percent) || 0));
    if (dom.topicCoverageBadge) {
      dom.topicCoverageBadge.textContent = `%${covPct}`;
    }
    if (dom.topicCoverageContainer) {
      const covered = metrics.covered_topics || [];
      const uncovered = metrics.uncovered_topics || [];
      const pills = [
        ...covered.map(
          (t) =>
            `<span class="text-[10px] px-1.5 py-0.5 rounded bg-emerald-950/80 border border-emerald-500/40 text-emerald-300">✓ ${escapeHtml(t)}</span>`
        ),
        ...uncovered.map(
          (t) =>
            `<span class="text-[10px] px-1.5 py-0.5 rounded bg-slate-950 border border-slate-800 text-slate-500">${escapeHtml(t)}</span>`
        ),
      ];
      dom.topicCoverageContainer.innerHTML = pills.join("");
    }
  }

export async function fetchAdaptiveProgress() {
    if (!state.sessionId) return;
    try {
      const res = await fetch(`${API_BASE}/api/v1/interviews/${state.sessionId}/progress`);
      if (!res.ok) return;
      const data = await res.json();
      if (data.adaptive_metrics) {
        renderAdaptiveProgress(data.adaptive_metrics);
      }
    } catch (_) {}
  }

export async function syncDifficultyConfigToServer(selectedVal) {
    const isAuto = selectedVal === "auto";
    const payload = isAuto
      ? { difficulty_mode: "auto", difficulty_level: null }
      : { difficulty_mode: "manual", difficulty_level: selectedVal };

    if (state.isConnected) {
      sendWsJson({
        type: "set_difficulty_config",
        ...payload,
      });
      return;
    }
    if (state.sessionId) {
      try {
        const res = await fetch(`${API_BASE}/api/v1/interviews/${state.sessionId}/difficulty`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        });
        if (res.ok) {
          const data = await res.json();
          if (data.adaptive_metrics) renderAdaptiveProgress(data.adaptive_metrics);
        }
      } catch (_) {}
    }
  }

export const DRAWER_TITLES = {
    whiteboard: "Sistem tasarımı",
    dialogue: "Sohbet Geçmişi",
    code: "Canlı Kodlama Editörü",
    cv: "CV, İş İlanı & İlerleme",
    settings: "Ses, Avatar & Ayarlar",
  };

export let activeDrawerTab = null;

export function pauseInterviewTimer() {
    state.adaptive.timerRunning = false;
    if (dom.toggleTimerBtn) {
      dom.toggleTimerBtn.classList.add("text-amber-300");
      dom.toggleTimerBtn.classList.remove("text-emerald-300");
    }
  }

export function showLobbyView() {
    window.scrollTo(0, 0);
    document.getElementById('pressureLobby').append(document.getElementById('pressureControls'));
    document.getElementById('livePressure').value = '2';
    if (dom.lobbyView) dom.lobbyView.classList.remove("hidden");
    if (dom.roomView) dom.roomView.classList.add("hidden");
    if (dom.roomHeaderMeta) {
      dom.roomHeaderMeta.classList.add("hidden");
      dom.roomHeaderMeta.classList.remove("flex");
    }
    if (dom.roomRolePill) dom.roomRolePill.classList.add("hidden");
    if (dom.backToLobbyBtn) {
      dom.backToLobbyBtn.classList.add("hidden");
      dom.backToLobbyBtn.classList.remove("inline-flex");
    }
    if (dom.openReportModalBtn) {
      dom.openReportModalBtn.classList.add("hidden");
      dom.openReportModalBtn.classList.remove("inline-flex");
    }
    closeRoomDrawer();
    refreshPastSessionsList();
  }

export function showRoomView() {
    window.scrollTo(0, 0);
    document.getElementById('centerStageColumn').prepend(document.getElementById('pressureControls'));
    if (dom.lobbyView) dom.lobbyView.classList.add("hidden");
    if (dom.roomView) dom.roomView.classList.remove("hidden");
    if (dom.roomHeaderMeta) {
      dom.roomHeaderMeta.classList.remove("hidden");
      dom.roomHeaderMeta.classList.add("flex");
    }
    if (dom.roomRolePill) {
      dom.roomRolePill.textContent = (dom.roleTitleInput && dom.roleTitleInput.value.trim()) || "Teknik Mülakat";
      dom.roomRolePill.classList.remove("hidden");
    }
    if (dom.backToLobbyBtn) {
      dom.backToLobbyBtn.classList.remove("hidden");
      dom.backToLobbyBtn.classList.add("inline-flex");
    }
    if (dom.openReportModalBtn) {
      dom.openReportModalBtn.classList.remove("hidden");
      dom.openReportModalBtn.classList.add("inline-flex");
    }
  }

export function closeRoomDrawer() {
    activeDrawerTab = null;
    if (dom.roomDrawer) dom.roomDrawer.classList.add("hidden");
    document.querySelectorAll(".drawer-toggle-btn").forEach((btn) => {
      btn.classList.remove("bg-indigo-600", "text-white", "border-indigo-400");
      btn.classList.add("bg-slate-800/80", "text-slate-200");
    });
  }

export function openRoomDrawer(tabName) {
    if (!dom.roomDrawer) return;
    activeDrawerTab = tabName;
    dom.roomDrawer.classList.remove("hidden");
    if (dom.roomDrawerTitle) {
      dom.roomDrawerTitle.textContent = DRAWER_TITLES[tabName] || "Panel";
    }
    document.querySelectorAll("[data-drawer-panel]").forEach((panel) => {
      const match = panel.getAttribute("data-drawer-panel") === tabName;
      panel.classList.toggle("hidden", !match);
      panel.classList.toggle("flex", match);
    });
    document.querySelectorAll(".drawer-toggle-btn").forEach((btn) => {
      const match = btn.getAttribute("data-drawer-tab") === tabName;
      btn.classList.toggle("bg-indigo-600", match);
      btn.classList.toggle("text-white", match);
      btn.classList.toggle("bg-slate-800/80", !match);
      btn.classList.toggle("text-slate-200", !match);
    });
  }

export function toggleRoomDrawer(tabName) {
    if (activeDrawerTab === tabName) {
      closeRoomDrawer();
    } else {
      openRoomDrawer(tabName);
    }
  }

export async function launchInterviewFromLobby() {
    if (dom.interviewConsent && !dom.interviewConsent.reportValidity()) return;
    if (!document.getElementById('liveMinutes').reportValidity()) return;
    ensurePlaybackAudioContext();
    const selectedFile = dom.resumeFileInput && dom.resumeFileInput.files && dom.resumeFileInput.files[0];

    if (dom.startSessionBtn) {
      dom.startSessionBtn.disabled = true;
      dom.startSessionBtn.querySelector("span").textContent = "Oturum hazırlanıyor...";
    }

    // Önceki CV badge'ini, diyalog geçmişini ve süreyi yeni oturum için sıfırla
    if (dom.roomCvActiveBadge) {
      dom.roomCvActiveBadge.classList.add("hidden");
      dom.roomCvActiveBadge.classList.remove("inline-flex");
    }
    if (dom.roomQuickChipsRow) {
      dom.roomQuickChipsRow.classList.remove("hidden");
    }
    if (dom.dialogueStreamContainer) {
      dom.dialogueStreamContainer.innerHTML = `
        <div class="p-3 rounded-xl bg-slate-900/70 border border-slate-800 text-slate-400">
          Mülakat konuşmaları burada anlık olarak kayıt altına alınır.
        </div>
      `;
    }
    startInterviewTimer(true);

    try {
      await createAndConnectSession();
      if (!state.sessionId || !state.isConnected) return;

      let cvUploaded = false;
      if (selectedFile) {
        if (dom.startSessionBtn) {
          dom.startSessionBtn.disabled = true;
          dom.startSessionBtn.querySelector("span").textContent = "CV analiz ediliyor...";
        }
        cvUploaded = await uploadResumePdf();
      }

      // Mülakat Odasına geç
      showRoomView();

      // İsteğe bağlı: Kamera & Mikrofonu otomatik aç
      if (dom.lobbyAutoMediaToggle && dom.lobbyAutoMediaToggle.checked && !state.mediaStream) {
        await toggleCameraAndMicrophone();
      }

      // İsteğe bağlı: LiveAvatar HD görüntüyü otomatik başlat
      if (dom.lobbyAutoAvatarToggle && dom.lobbyAutoAvatarToggle.checked && !state.liveavatar.connected) {
        await connectLiveAvatar();
      }

      // İsteğe bağlı: Mülakatçı karşılama mesajı ile başlasın
      if (dom.lobbyAutoGreetToggle && dom.lobbyAutoGreetToggle.checked && state.isConnected) {
        const greetingPrompt = cvUploaded
          ? "Merhaba, mülakata hazırım. Yüklediğim özgeçmişe göre ilk sorunuzla başlayabiliriz."
          : "Merhaba, mülakata hazırım. İlk sorunuzla başlayabiliriz.";
        if (dom.roomQuickChipsRow) dom.roomQuickChipsRow.classList.add("hidden");
        appendDialogueMessage({
          role: "candidate",
          title: `${(dom.candidateNameInput && dom.candidateNameInput.value.trim()) || "Aday"}`,
          text: greetingPrompt,
          badge: cvUploaded ? "CV ile Başlandı" : "Başlangıç",
        });
        sendWsJson({
          type: "candidate_input",
          text: greetingPrompt,
        });
      }
    } finally {
      if (dom.startSessionBtn) {
        dom.startSessionBtn.disabled = false;
        dom.startSessionBtn.querySelector("span").textContent = "Mülakata başla";
      }
    }
  }

export function closeShortcutsModal() {
    if (!dom.shortcutsModal) return;
    dom.shortcutsModal.classList.add("hidden");
    dom.shortcutsModal.classList.remove("flex");
  }

export function openShortcutsModal() {
    if (!dom.shortcutsModal) return;
    dom.shortcutsModal.classList.remove("hidden");
    dom.shortcutsModal.classList.add("flex");
  }

export function stageLabel(stage) {
  const labels = {
    introduction: 'Tanışma', background: 'Deneyim', technical_deep_dive: 'Teknik görüşme',
    scenario_simulation: 'Senaryo', behavioral: 'Davranışsal görüşme',
    candidate_questions: 'Soruların', wrap_up: 'Kapanış'
  };
  return labels[stage] || 'Görüşme';
}

(function mountTechnicalIssueButton() {
  if (!dom.roomHeaderMeta || dom.roomHeaderMeta.querySelector('[data-tech-issue-btn]')) return;
  const btn = document.createElement('button');
  btn.type = 'button';
  btn.setAttribute('data-tech-issue-btn', '1');
  btn.className = 'px-2 py-0.5 rounded bg-rose-950 border border-rose-500/45 text-rose-200 text-[11px] font-semibold cursor-pointer';
  btn.textContent = 'Teknik Sorun Bildir';
  btn.addEventListener('click', async () => {
    if (!state.sessionId) return;
    const desc = window.prompt('Yaşadığınız teknik sorunu kısaca yazın (yeniden mülakat hakkı talebi iletilir):');
    if (!desc || desc.trim().length < 3) return;
    try {
      const res = await fetch(`${API_BASE}/api/v1/interviews/${encodeURIComponent(state.sessionId)}/technical-issue`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          category: state.isConnected ? 'audio' : 'network',
          description: desc.trim(),
          retake_requested: true,
          diagnostics: {
            ws_connected: Boolean(state.isConnected),
            mic_enabled: Boolean(state.isMicEnabled),
            camera_enabled: Boolean(state.isCameraEnabled),
            user_agent: navigator.userAgent,
          },
        }),
      });
      if (res.ok) showToast('Teknik sorun ve yeniden hak talebiniz İK ekibine iletildi.', 'success');
    } catch (_) {
      showToast('Teknik sorun bildirimi gönderilemedi.', 'error');
    }
  });
  dom.roomHeaderMeta.appendChild(btn);
})();
