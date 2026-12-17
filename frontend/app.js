import { closeInterviewSocket } from './js/ws.js';
import './js/whiteboard.js';
import { API_BASE, WS_BASE, state, dom } from './js/state.js';
import { showToast, logTelemetry, resetTelemetryCounter, uploadResumePdf, runRagSemanticSearch, sendCandidateText, updateResumeSelectionUI, refreshPastSessionsList, updatePresetHintUI, loadInterviewPresetsCatalog, syncInterviewConfigToServer, analyzeJobDescription, toggleInterviewTimer, syncDifficultyConfigToServer, pauseInterviewTimer, showLobbyView, closeRoomDrawer, openRoomDrawer, toggleRoomDrawer, launchInterviewFromLobby, closeShortcutsModal, openShortcutsModal } from './js/room_ui.js';
import { stopAllInterviewerAudioImmediately } from './js/audio_sync.js';
import { configureSpeech, toggleCameraAndMicrophone, stopMediaDevices, triggerImmediateVadBargeIn } from './js/vad_stt.js';
import { startFacialAffectAnalysis, stopFacialAffectAnalysis } from './js/facial_affect.js';
import { getEffectiveSelectedAvatarMeta, syncVoiceConfigToServer, loadVoiceCatalog, loadLiveAvatarList, disconnectLiveAvatar, connectLiveAvatar, applyCustomVoiceId } from './js/liveavatar.js';
import { submitCandidateCode, loadCodingChallenges, applySelectedChallengeTemplate, runCodeInSandbox } from './js/coding.js';
import { latestEvaluationReport, openEvaluationReportModal, closeEvaluationReportModal, closeAnalyticsModal, loadAndRenderAnalyticsDashboard, stopReplayPlayback, closeReplayModal, speakReplayTurnIfEnabled, renderReplayTimelineAndBody, openReplayModalForSession, requestFullSessionCoaching, scheduleNextReplayStep } from './js/modals.js';
import { closeTechCheck, isTechCheckOpen } from './js/tech_check.js';
import { closeAuthModal, closeTeamModal, initAuthWorkspace } from './js/auth_workspace.js';
import { closeJobsModal, initJobsPanel } from './js/jobs_panel.js';
import { closeEmailModal, initEmailPanel } from './js/email_panel.js';
import { closeNotificationsModal, initNotificationsPanel } from './js/notifications_panel.js';
import { closeScheduleModal, initCalendarScheduling } from './js/calendar_schedule.js';

initAuthWorkspace();
initJobsPanel();
initEmailPanel();
initNotificationsPanel();
initCalendarScheduling();

dom.startSessionBtn.addEventListener("click", () => {
    if (isTechCheckOpen()) closeTechCheck();
    launchInterviewFromLobby();
  });

dom.resumeFileInput.addEventListener("change", () => {
    updateResumeSelectionUI();
    // Eğer zaten mülakat odasındaysak yeni seçilen CV'yi hemen yükle
    if (dom.roomView && !dom.roomView.classList.contains("hidden") && state.sessionId) {
      uploadResumePdf();
    }
  });

dom.uploadResumeBtn.addEventListener("click", uploadResumePdf);

dom.ragSearchBtn.addEventListener("click", runRagSemanticSearch);

dom.ragSearchInput.addEventListener("keydown", (e) => {
    if (e.key === "Enter") runRagSemanticSearch();
  });

dom.toggleMediaBtn.addEventListener("click", toggleCameraAndMicrophone);

dom.toggleCameraBtn.addEventListener("click", () => {
    if (!state.mediaStream) return;
    const videoTrack = state.mediaStream.getVideoTracks()[0];
    if (!videoTrack) return;
    state.isCameraEnabled = !videoTrack.enabled;
    videoTrack.enabled = state.isCameraEnabled;
    dom.toggleCameraBtn.textContent = state.isCameraEnabled ? "Kamera açık" : "Kamera Kapalı";
    dom.cameraPlaceholderOverlay.classList.toggle("hidden", state.isCameraEnabled);
    if (state.isCameraEnabled) {
      startFacialAffectAnalysis(dom.candidateVideo);
    } else {
      stopFacialAffectAnalysis();
    }
  });

function applyInterviewMode() {
    const assessment = state.interviewMode === "assessment";
    dom.interviewMode.value = state.interviewMode;
    document.documentElement.classList.toggle("assessment", assessment);
    dom.adaptiveDifficultySelect.disabled = assessment;
  }
dom.interviewMode.disabled = state.interviewMode === "assessment";
dom.interviewMode.addEventListener("change", () => {
    if (dom.interviewMode.disabled) return;
    state.interviewMode = dom.interviewMode.value;
    applyInterviewMode();
  });
applyInterviewMode();

dom.toggleMicBtn.addEventListener("click", () => {
    if (!state.mediaStream) return;
    const audioTrack = state.mediaStream.getAudioTracks()[0];
    if (!audioTrack) return;
    state.isMicEnabled = !audioTrack.enabled;
    audioTrack.enabled = state.isMicEnabled;
    if (state.streamingAvailable) configureSpeech(true);
    dom.toggleMicBtn.textContent = state.isMicEnabled ? "Mikrofon açık" : "Mikrofon Sessiz";
    dom.candidateMicDot.className = state.isMicEnabled
      ? "w-2.5 h-2.5 rounded-full bg-emerald-400 animate-pulse"
      : "w-2.5 h-2.5 rounded-full bg-rose-500";
  });

dom.manualInterruptBtn.addEventListener("click", () => {
    if (!state.isConnected) {
      showToast("Söz kesme sinyalini test etmek için önce oturumu başlatın.", "warning");
      return;
    }
    triggerImmediateVadBargeIn("manual_emergency_button", state.currentRms);
  });

dom.vadOutputMode.addEventListener("click", () => {
    state.headphones = !state.headphones;
    dom.vadOutputMode.setAttribute("aria-pressed", String(state.headphones));
    dom.vadOutputMode.textContent = state.headphones ? "Kulaklık modu" : "Hoparlör modu";
    state.vadSpeechFrames = 0;
  });

dom.vadThresholdSlider.addEventListener("input", () => {
    const sliderVal = Number(dom.vadThresholdSlider.value); // 5..60
    state.vadThreshold = Number((sliderVal * 0.0025).toFixed(3));
    dom.vadThresholdValueLabel.textContent = state.vadThreshold.toFixed(3);
    dom.vadThresholdMarker.style.left = `${Math.min(95, sliderVal)}%`;
  });

dom.sendCandidateInputBtn.addEventListener("click", () => sendCandidateText(false));

dom.sendBargeInBtn.addEventListener("click", () => sendCandidateText(true));

dom.candidateInputBox.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      sendCandidateText(false);
    }
  });

dom.clearTranscriptBtn.addEventListener("click", () => {
    dom.dialogueStreamContainer.innerHTML = "";
  });

dom.clearLogsBtn.addEventListener("click", () => {
    dom.telemetryLogContainer.innerHTML = "";
    resetTelemetryCounter();
    if (dom.telemetryCountBadge) dom.telemetryCountBadge.textContent = "0";
  });

if (dom.openReportModalBtn) {
    dom.openReportModalBtn.addEventListener("click", openEvaluationReportModal);
  }

if (dom.closeReportModalBtn) {
    dom.closeReportModalBtn.addEventListener("click", closeEvaluationReportModal);
  }

if (dom.reportModal) {
    dom.reportModal.addEventListener("click", (e) => {
      if (e.target === dom.reportModal) closeEvaluationReportModal();
    });
  }

if (dom.downloadReportMdBtn) {
    dom.downloadReportMdBtn.addEventListener("click", () => {
      if (!latestEvaluationReport || !latestEvaluationReport.markdown_report) return;
      const blob = new Blob([latestEvaluationReport.markdown_report], { type: "text/markdown;charset=utf-8" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `interview-report-${(state.sessionId || "session").slice(0, 8)}.md`;
      a.click();
      URL.revokeObjectURL(url);
    });
  }

if (dom.downloadReportJsonBtn) {
    dom.downloadReportJsonBtn.addEventListener("click", async () => {
      if (!state.sessionId) return;
      try {
        const res = await fetch(
          `${API_BASE}/api/v1/interviews/${state.sessionId}/report/export?format=json`
        );
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const blob = await res.blob();
        const url = URL.createObjectURL(blob);
        const a = document.createElement("a");
        a.href = url;
        a.download = `interview-report-${state.sessionId.slice(0, 8)}.json`;
        a.click();
        URL.revokeObjectURL(url);
        logTelemetry("REST", "REPORT_EXPORT_JSON", `session=${state.sessionId.slice(0, 8)}`);
      } catch (err) {
        logTelemetry("ERR", "REPORT_EXPORT_ERROR", err.message);
      }
    });
  }

if (dom.printReportBtn) {
    dom.printReportBtn.addEventListener("click", () => {
      if (state.sessionId) {
        const exportUrl = `${API_BASE}/api/v1/interviews/${state.sessionId}/report/export?format=html`;
        const win = window.open(exportUrl, "_blank", "noopener");
        if (win) return;
      }
      window.print();
    });
  }

if (dom.refreshSessionsBtn) {
    dom.refreshSessionsBtn.addEventListener("click", refreshPastSessionsList);
  }

refreshPastSessionsList();

window.addEventListener("beforeunload", () => {
    if (state.liveavatar.connected && state.sessionId) {
      try {
        fetch(`${API_BASE}/api/v1/interviews/${state.sessionId}/avatar/liveavatar/stop`, {
          method: "POST",
          keepalive: true,
        });
      } catch (_) {}
    }
  });

loadVoiceCatalog();

loadLiveAvatarList();

if (dom.liveavatarSelect) {
    dom.liveavatarSelect.addEventListener("change", () => {
      const av = getEffectiveSelectedAvatarMeta();
      syncVoiceConfigToServer();
      logTelemetry(
        "VOICE",
        "AVATAR_SELECTED",
        `avatar="${av.name || "Otomatik"}" gender=${av.gender || "unknown"} mode=${state.voice.mode} voice=${state.voice.resolvedVoiceName}`
      );
    });
  }

if (dom.ttsVoiceSelect) {
    dom.ttsVoiceSelect.addEventListener("change", () => {
      const val = (dom.ttsVoiceSelect.value || "auto").trim();
      if (val === "custom") {
        if (dom.customVoiceIdWrapper) {
          dom.customVoiceIdWrapper.classList.remove("hidden");
        }
        if (dom.customVoiceIdInput) {
          dom.customVoiceIdInput.focus();
        }
        return;
      }
      if (dom.customVoiceIdWrapper) {
        dom.customVoiceIdWrapper.classList.add("hidden");
      }
      if (val === "auto") {
        state.voice.mode = "auto";
        state.voice.selectedVoiceId = "";
      } else {
        state.voice.mode = "manual";
        state.voice.selectedVoiceId = val;
      }
      syncVoiceConfigToServer();
      logTelemetry(
        "VOICE",
        "VOICE_CHANGED",
        `mode=${state.voice.mode} voice=${state.voice.resolvedVoiceName} (${(state.voice.resolvedVoiceId || "").slice(0, 10)})`
      );
    });
  }

if (dom.applyCustomVoiceBtn) {
    dom.applyCustomVoiceBtn.addEventListener("click", applyCustomVoiceId);
  }

if (dom.customVoiceIdInput) {
    dom.customVoiceIdInput.addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        applyCustomVoiceId();
      }
    });
  }

if (dom.connectHeygenBtn) {
    dom.connectHeygenBtn.addEventListener("click", connectLiveAvatar);
  }

if (dom.toggleCodeEditorBtn && dom.codeEditorPanel) {
    dom.toggleCodeEditorBtn.addEventListener("click", () => {
      const isHidden = dom.codeEditorPanel.classList.toggle("hidden");
      dom.toggleCodeEditorBtn.textContent = isHidden ? "Editörü Aç ▾" : "Editörü Gizle ▴";
    });
  }

if (dom.submitCodeBtn) {
    dom.submitCodeBtn.addEventListener("click", submitCandidateCode);
  }

if (dom.codeEditorTextarea) {
    dom.codeEditorTextarea.addEventListener("keydown", (e) => {
      if (e.key === "Tab") {
        e.preventDefault();
        const start = dom.codeEditorTextarea.selectionStart;
        const end = dom.codeEditorTextarea.selectionEnd;
        const val = dom.codeEditorTextarea.value;
        dom.codeEditorTextarea.value = val.substring(0, start) + "    " + val.substring(end);
        dom.codeEditorTextarea.selectionStart = dom.codeEditorTextarea.selectionEnd = start + 4;
      }
    });
  }

if (dom.interviewPresetSelect) {
    dom.interviewPresetSelect.addEventListener("change", () => {
      const newPresetId = dom.interviewPresetSelect.value;
      state.interviewConfig.presetId = newPresetId;
      const preset = state.interviewConfig.presetsById[newPresetId];
      if (preset && preset.default_role_title && dom.roleTitleInput) {
        const currentVal = dom.roleTitleInput.value.trim();
        const isDefault =
          !currentVal ||
          currentVal === state.interviewConfig.lastAutoRoleTitle ||
          Object.values(state.interviewConfig.presetsById).some((p) => p.default_role_title === currentVal);
        if (isDefault) {
          dom.roleTitleInput.value = preset.default_role_title;
          state.interviewConfig.lastAutoRoleTitle = preset.default_role_title;
        }
      }
      updatePresetHintUI();
      syncInterviewConfigToServer();
      logTelemetry("CFG", "PRESET_CHANGED", `preset=${newPresetId}`);
    });
  }

if (dom.interviewerPersonaSelect) {
    dom.interviewerPersonaSelect.addEventListener("change", () => {
      state.interviewConfig.personaId = dom.interviewerPersonaSelect.value;
      updatePresetHintUI();
      syncInterviewConfigToServer();
      logTelemetry("CFG", "PERSONA_CHANGED", `persona=${state.interviewConfig.personaId}`);
    });
  }

if (dom.fillSampleJdBtn && dom.jobDescriptionInput) {
    dom.fillSampleJdBtn.addEventListener("click", () => {
      dom.jobDescriptionInput.value =
        "Senior Backend & AI Systems Engineer\n" +
        "Requirements:\n" +
        "- 4+ years experience with Python, FastAPI, PostgreSQL and pgvector\n" +
        "- Production distributed systems with Kafka, Redis, Docker and Kubernetes\n" +
        "- Strong System Design, OpenTelemetry observability and CI/CD pipelines\n" +
        "Nice to have:\n" +
        "- LangGraph, WebRTC, Terraform and Grafana experience";
    });
  }

if (dom.analyzeJdBtn) {
    dom.analyzeJdBtn.addEventListener("click", analyzeJobDescription);
  }

loadInterviewPresetsCatalog();

if (dom.toggleTimerBtn) {
    dom.toggleTimerBtn.addEventListener("click", toggleInterviewTimer);
  }

if (dom.adaptiveDifficultySelect) {
    dom.adaptiveDifficultySelect.addEventListener("change", () => {
      const val = dom.adaptiveDifficultySelect.value || "auto";
      syncDifficultyConfigToServer(val);
      logTelemetry("ADAPT", "DIFFICULTY_MODE_CHANGED", `selection=${val}`);
    });
  }

if (dom.codingChallengeSelect) {
    dom.codingChallengeSelect.addEventListener("change", applySelectedChallengeTemplate);
  }

if (dom.codeLanguageSelect) {
    dom.codeLanguageSelect.addEventListener("change", () => {
      if (state.coding.selectedChallengeId) {
        applySelectedChallengeTemplate();
      }
    });
  }

if (dom.runCodeSandboxBtn) {
    dom.runCodeSandboxBtn.addEventListener("click", runCodeInSandbox);
  }

loadCodingChallenges();

if (dom.openAnalyticsModalBtn && dom.analyticsModal) {
    dom.openAnalyticsModalBtn.addEventListener("click", () => {
      dom.analyticsModal.classList.remove("hidden");
      dom.analyticsModal.classList.add("flex");
      loadAndRenderAnalyticsDashboard();
    });
  }

if (dom.closeAnalyticsModalBtn) {
    dom.closeAnalyticsModalBtn.addEventListener("click", closeAnalyticsModal);
  }

if (dom.refreshAnalyticsBtn) {
    dom.refreshAnalyticsBtn.addEventListener("click", loadAndRenderAnalyticsDashboard);
  }

if (dom.analyticsModal) {
    dom.analyticsModal.addEventListener("click", (e) => {
      if (e.target === dom.analyticsModal) closeAnalyticsModal();
    });
  }

if (dom.openReplayModalBtn) {
    dom.openReplayModalBtn.addEventListener("click", () => openReplayModalForSession(state.sessionId));
  }

if (dom.closeReplayModalBtn) {
    dom.closeReplayModalBtn.addEventListener("click", closeReplayModal);
  }

if (dom.replayModal) {
    dom.replayModal.addEventListener("click", (e) => {
      if (e.target === dom.replayModal) closeReplayModal();
    });
  }

if (dom.replayPrevBtn) {
    dom.replayPrevBtn.addEventListener("click", () => {
      stopReplayPlayback();
      if (!state.replay.payload) return;
      state.replay.currentIdx = Math.max(0, state.replay.currentIdx - 1);
      renderReplayTimelineAndBody();
      speakReplayTurnIfEnabled((state.replay.payload.turns || [])[state.replay.currentIdx]);
    });
  }

if (dom.replayNextBtn) {
    dom.replayNextBtn.addEventListener("click", () => {
      stopReplayPlayback();
      if (!state.replay.payload) return;
      const maxIdx = Math.max(0, (state.replay.payload.turns || []).length - 1);
      state.replay.currentIdx = Math.min(maxIdx, state.replay.currentIdx + 1);
      renderReplayTimelineAndBody();
      speakReplayTurnIfEnabled((state.replay.payload.turns || [])[state.replay.currentIdx]);
    });
  }

if (dom.replayPlayToggleBtn) {
    dom.replayPlayToggleBtn.addEventListener("click", () => {
      if (state.replay.playing) {
        stopReplayPlayback();
        return;
      }
      const turns = (state.replay.payload && state.replay.payload.turns) || [];
      if (turns.length === 0) return;
      if (state.replay.currentIdx >= turns.length - 1) {
        state.replay.currentIdx = 0;
        renderReplayTimelineAndBody();
      }
      state.replay.playing = true;
      dom.replayPlayToggleBtn.textContent = "Duraklat";
      speakReplayTurnIfEnabled(turns[state.replay.currentIdx]);
      scheduleNextReplayStep();
    });
  }

if (dom.coachAllTurnsBtn) {
    dom.coachAllTurnsBtn.addEventListener("click", requestFullSessionCoaching);
  }

document.querySelectorAll(".drawer-toggle-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const tab = btn.getAttribute("data-drawer-tab");
      if (tab) toggleRoomDrawer(tab);
    });
  });

if (dom.closeRoomDrawerBtn) {
    dom.closeRoomDrawerBtn.addEventListener("click", closeRoomDrawer);
  }

if (dom.resumeDropZone && dom.resumeFileInput) {
    ["dragenter", "dragover"].forEach((evt) => {
      dom.resumeDropZone.addEventListener(evt, (e) => {
        e.preventDefault();
        e.stopPropagation();
        dom.resumeDropZone.classList.add("dropzone-active");
      });
    });
    ["dragleave", "drop"].forEach((evt) => {
      dom.resumeDropZone.addEventListener(evt, (e) => {
        e.preventDefault();
        e.stopPropagation();
        dom.resumeDropZone.classList.remove("dropzone-active");
      });
    });
    dom.resumeDropZone.addEventListener("drop", (e) => {
      const files = e.dataTransfer && e.dataTransfer.files;
      if (files && files.length > 0) {
        const file = files[0];
        if (!file.name.toLowerCase().endsWith(".pdf")) {
          showToast("Lütfen yalnızca PDF (.pdf) formatında bir özgeçmiş yükleyin.", "warning");
          return;
        }
        try {
          const dt = new DataTransfer();
          dt.items.add(file);
          dom.resumeFileInput.files = dt.files;
          updateResumeSelectionUI();
        } catch (_) {}
      }
    });
  }

if (dom.clearResumeFileBtn && dom.resumeFileInput) {
    dom.clearResumeFileBtn.addEventListener("click", () => {
      dom.resumeFileInput.value = "";
      updateResumeSelectionUI();
    });
  }

if (dom.drawerPickCvBtn && dom.resumeFileInput) {
    dom.drawerPickCvBtn.addEventListener("click", () => {
      dom.resumeFileInput.click();
    });
  }

if (dom.backToLobbyBtn) {
    dom.backToLobbyBtn.addEventListener("click", async () => {
      stopAllInterviewerAudioImmediately();
      pauseInterviewTimer();
      if (state.mediaStream) stopMediaDevices();
      if (state.liveavatar.connected) await disconnectLiveAvatar(true);
      closeInterviewSocket();
      showLobbyView();
    });
  }

if (dom.endInterviewBtn) {
    dom.endInterviewBtn.addEventListener("click", async () => {
      stopAllInterviewerAudioImmediately();
      pauseInterviewTimer();
      if (state.mediaStream) stopMediaDevices();
      if (state.liveavatar.connected) await disconnectLiveAvatar(true);
      if (state.sessionId) {
        try {
          await fetch(`${API_BASE}/api/v1/interviews/${state.sessionId}/complete`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ trigger_source: "ui_end_button" }),
          });
        } catch (_) {}
      }
      await openEvaluationReportModal();
    });
  }

document.querySelectorAll(".quick-start-chip").forEach((chip) => {
    chip.addEventListener("click", async () => {
      const action = chip.getAttribute("data-quick-action");
      if (action === "open-code") {
        openRoomDrawer("code");
        if (dom.codingChallengeSelect && !dom.codingChallengeSelect.value) {
          dom.codingChallengeSelect.value = "sliding_window_rate_limiter";
          applySelectedChallengeTemplate();
        }
        showToast("Canlı kodlama editörü ve örnek görev açıldı.", "info", 2400);
        return;
      }
      let promptText = chip.getAttribute("data-quick-prompt");
      if (state.language === "en" && promptText?.startsWith("Merhaba")) promptText = "Hello, I am ready. Let's start with my resume.";
      if (promptText && dom.candidateInputBox) {
        dom.candidateInputBox.value = promptText;
        await sendCandidateText(false);
      }
    });
  });

if (dom.openShortcutsModalBtn) {
    dom.openShortcutsModalBtn.addEventListener("click", openShortcutsModal);
  }

if (dom.closeShortcutsModalBtn) {
    dom.closeShortcutsModalBtn.addEventListener("click", closeShortcutsModal);
  }

if (dom.shortcutsModal) {
    dom.shortcutsModal.addEventListener("click", (e) => {
      if (e.target === dom.shortcutsModal) closeShortcutsModal();
    });
  }

window.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      if (isTechCheckOpen()) closeTechCheck();
      closeAuthModal();
      closeTeamModal();
      closeJobsModal();
      closeEmailModal();
      closeNotificationsModal();
      closeScheduleModal();
      closeEvaluationReportModal();
      closeAnalyticsModal();
      closeReplayModal();
      closeShortcutsModal();
      closeRoomDrawer();
      return;
    }
    const tag = (document.activeElement && document.activeElement.tagName) || "";
    const isTyping = tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT";

    if (e.altKey && (e.key === "i" || e.key === "I")) {
      e.preventDefault();
      if (dom.manualInterruptBtn) dom.manualInterruptBtn.click();
    } else if (e.altKey && (e.key === "m" || e.key === "M")) {
      e.preventDefault();
      if (dom.toggleMicBtn && !dom.toggleMicBtn.disabled) dom.toggleMicBtn.click();
    } else if (!isTyping && e.key === "?") {
      e.preventDefault();
      openShortcutsModal();
    }
  });

logTelemetry("SYS", "STUDIO_READY", `API=${API_BASE} | WS=${WS_BASE}`);

dom.eraseInterview.hidden = !sessionStorage.getItem("eraseInterview");
dom.eraseInterview.onclick = async () => {
  if (!confirm("Son görüşmenin kayıtları ve raporu kalıcı olarak silinsin mi?")) return;
  try {
    const [sid, token] = JSON.parse(sessionStorage.getItem("eraseInterview"));
    if (state.sessionId === sid && state.ws && state.ws.readyState === WebSocket.OPEN) {
      const socket = state.ws;
      await new Promise(resolve => {
        socket.addEventListener("close", resolve, {once:true});
        socket.close();
        setTimeout(resolve, 2000);
      });
    }
    const response = await fetch(API_BASE + "/api/v1/interviews/" + encodeURIComponent(sid), {
      method:"DELETE",headers:{"X-Deletion-Token":token}
    });
    if (!response.ok) throw new Error(response.status === 409 ? "Önce görüşmeden çıkın." : "Silme başarısız.");
    sessionStorage.removeItem("eraseInterview");
    location.reload();
  } catch(err) { showToast(err.message,"error"); }
};

let hiddenAtTs = null;
document.addEventListener("visibilitychange", () => {
  if (!state.sessionId || !state.isConnected) return;
  if (document.hidden) {
    hiddenAtTs = Date.now();
  } else if (hiddenAtTs !== null) {
    const durationMs = Math.max(0, Date.now() - hiddenAtTs);
    hiddenAtTs = null;
    fetch(`${API_BASE}/api/v1/interviews/${encodeURIComponent(state.sessionId)}/integrity-signals`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ type: "tab_away", duration_ms: durationMs }),
    }).catch(() => {});
  }
});

if (dom.codeEditorInput) {
  dom.codeEditorInput.addEventListener("paste", (event) => {
    if (!state.sessionId || !state.isConnected) return;
    const text = (event.clipboardData && event.clipboardData.getData("text")) || "";
    if (text.length >= 40) {
      fetch(`${API_BASE}/api/v1/interviews/${encodeURIComponent(state.sessionId)}/integrity-signals`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ type: "code_bulk_paste", char_count: text.length }),
      }).catch(() => {});
    }
  });
}
