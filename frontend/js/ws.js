import { API_BASE, WS_BASE, state, dom } from './state.js';
import { stageLabel, showToast, logTelemetry, appendDialogueMessage, updatePresetHintUI, renderJdGapAnalysis, startInterviewTimer, renderAdaptiveProgress, renderDirectorMove, fetchAdaptiveProgress } from './room_ui.js';
import { stopAllInterviewerAudioImmediately, freezeDialogueCardAsInterrupted, startNewSyncTurn, handleIncomingTtsChunk, appendStreamingSentence, handleTurnStreamComplete, captureAndStopInterviewerPlayback, setInterviewerSpeakingState } from './audio_sync.js';
import { initiateWebRTCOffer, configureSpeech, handleCandidateFinalSpeech } from './vad_stt.js';
import { disconnectLiveAvatar, handleLiveAvatarServerEvent, getEffectiveSelectedAvatarMeta, updateActiveVoiceBadge, syncVoiceConfigToServer } from './liveavatar.js';
import { renderCodeExecutionOutput } from './coding.js';

const pressure = document.getElementById('livePressure');
function syncPressure() {
  const level = Number(pressure.value);
  if (state.ws?.readyState === WebSocket.OPEN) {
    sendWsJson({type:'live_pressure', level, opt_in:level === 5});
  }
}
pressure?.addEventListener('change', syncPressure);
document.getElementById('stopPressure')?.addEventListener('click', () => {
  pressure.value = '1';
  if (state.ws?.readyState === WebSocket.OPEN) {
    captureAndStopInterviewerPlayback('pressure_stop');
    sendWsJson({type:'interrupt'});
    syncPressure();
  }
});

export async function createAndConnectSession() {
    if (!dom.interviewConsent.reportValidity()) throw new Error("Görüşme için onay gerekli.");
    const candidateName = dom.candidateNameInput.value.trim() || "Deniz Kaya";
    const roleTitle = dom.roleTitleInput.value.trim() || "Senior Backend & AI Engineer";

    dom.candidateStageName.textContent = `${candidateName} (Aday)`;
    dom.startSessionBtn.disabled = true;
    dom.startSessionBtn.querySelector("span").textContent = "Oturum Başlatılıyor...";

    try {
      const selectedAvatarMeta = getEffectiveSelectedAvatarMeta();
      const presetId = (dom.interviewPresetSelect && dom.interviewPresetSelect.value) || state.interviewConfig.presetId;
      const personaId = (dom.interviewerPersonaSelect && dom.interviewerPersonaSelect.value) || state.interviewConfig.personaId;
      const jdText = (dom.jobDescriptionInput && dom.jobDescriptionInput.value.trim()) || "";
      state.interviewConfig.presetId = presetId;
      state.interviewConfig.personaId = personaId;

      const response = await fetch(`${API_BASE}/api/v1/interviews`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          consent: dom.interviewConsent.checked,
          candidate_name: candidateName,
          role_title: roleTitle,
          duration_minutes: dom.durationMinutes ? Number(dom.durationMinutes.value) : null,
          interview_language: dom.interviewLanguage ? dom.interviewLanguage.value : "tr",
          live_minutes: Number(document.getElementById('liveMinutes').value) || 30,
          interview_preset: presetId,
          interviewer_persona: personaId,
          job_description: jdText || null,
          candidate_profile: {
            source: "studio_web_ui",
            interview_mode: state.interviewMode,
            interview_preset: presetId,
            interviewer_persona: personaId,
            voice_mode: state.voice.mode,
            voice_id: state.voice.mode === "manual" ? state.voice.selectedVoiceId : null,
            liveavatar_avatar_id: selectedAvatarMeta.avatar_id || null,
            liveavatar_avatar_name: selectedAvatarMeta.name || null,
            liveavatar_avatar_gender: selectedAvatarMeta.gender || null,
          },
        }),
      });

      if (!response.ok) {
        throw new Error(`HTTP ${response.status}`);
      }

      const data = await response.json();
      if (data.jd_gap_analysis) {
        renderJdGapAnalysis(data.jd_gap_analysis);
      }
      state.sessionId = data.session_id;
      sessionStorage.setItem("eraseInterview", JSON.stringify([data.session_id, data.deletion_token]));
      dom.eraseInterview.hidden = false;
      state.currentStage = data.current_stage || "introduction";

      dom.sessionIdShort.textContent = state.sessionId.slice(0, 8) + "...";
      dom.currentStageBadge.textContent = stageLabel(state.currentStage);
      logTelemetry("REST", "SESSION_CREATED", `session_id=${state.sessionId} (${roleTitle})`);

      await connectWebSocket(state.sessionId);

      // Eğer kamera/mikrofon zaten açıksa WebRTC SDP Offer gönder
      if (state.mediaStream) {
        await initiateWebRTCOffer();
      }
    } catch (err) {
      logTelemetry("ERR", "SESSION_CREATE_FAILED", err.message);
      showToast(`Oturum başlatılamadı: ${err.message}`, "error");
    } finally {
      dom.startSessionBtn.disabled = false;
      dom.startSessionBtn.querySelector("span").textContent = "Mülakata başla";
    }
  }

let cancelConnection = null;

export function closeInterviewSocket() {
  cancelConnection?.();
  cancelConnection = null;
  state.isConnected = false;
  updateWsBadge(false);
}

export function connectWebSocket(sessionId) {
  closeInterviewSocket();
  const url = `${WS_BASE}/ws/interview/${sessionId}`;
  return new Promise(resolve => {
    let timer, active = true, resumed = false, attempts = 0;
    cancelConnection = () => {
      active = false;
      clearTimeout(timer);
      state.ws?.close();
      state.ws = null;
      resolve(false);
    };
    function open() {
      if (!active) return;
      const ws = new WebSocket(url);
      state.ws = ws;
      ws.onmessage = event => {
        if (!active || ws !== state.ws) return;
        try {
          const msg = JSON.parse(event.data);
          if (msg.type === "session_connected") {
            attempts = 0;
            state.isConnected = true;
            updateWsBadge(true);
            msg.resuming = resumed;
            handleServerWebSocketMessage(msg);
            if (typeof pressure !== "undefined" && pressure) syncPressure();
            if (!resumed) syncVoiceConfigToServer();
            startInterviewTimer(false);
            if (!msg.adaptive_metrics) fetchAdaptiveProgress();
            showToast(resumed ? "Bağlantı yenilendi." : "Mülakat oturumu bağlandı.", "success", 2400);
            resumed = true;
            resolve(true);
          } else handleServerWebSocketMessage(msg);
        } catch (err) { logTelemetry("ERR", "WS_PARSE_ERROR", err.message); }
      };
      ws.onclose = event => {
        if (!active || ws !== state.ws) return;
        state.isConnected = false;
        if (state.streamingStt) configureSpeech(false);
        updateWsBadge(false);
        stopAllInterviewerAudioImmediately();
        setInterviewerSpeakingState(false);
        if (state.liveavatar.connected || state.liveavatar.connecting) disconnectLiveAvatar(true);
        if ([1008,4001,4401,4403].includes(event.code)) {
          closeInterviewSocket();
          return;
        }
        const seconds = 2 ** Math.min(attempts++, 3);
        dom.wsStatusText.textContent = `Yeniden bağlanılıyor… ${seconds} sn`;
        timer = setTimeout(open, seconds * 1000);
      };
    }
    open();
  });
}

export function updateWsBadge(connected) {
    if (connected) {
      dom.wsStatusBadge.className =
        "flex items-center gap-2 px-3 py-1.5 rounded-lg bg-emerald-950/60 border border-emerald-500/40 text-emerald-300 font-semibold";
      dom.wsStatusDot.className = "w-2.5 h-2.5 rounded-full bg-emerald-400 animate-pulse";
      dom.wsStatusText.textContent = "Canlı Bağlantı Aktif";
    } else {
      dom.wsStatusBadge.className =
        "flex items-center gap-2 px-3 py-1.5 rounded-lg bg-slate-900 border border-slate-800 text-slate-400 font-medium";
      dom.wsStatusDot.className = "w-2.5 h-2.5 rounded-full bg-slate-500";
      dom.wsStatusText.textContent = "Bağlı Değil";
    }
  }

export function sendWsJson(payload) {
    if (!state.ws || state.ws.readyState !== WebSocket.OPEN) {
      logTelemetry("WARN", "WS_NOT_CONNECTED", "Önce oturumu başlatın");
      return false;
    }
    if (payload.type === 'candidate_input' && !payload.event_id && globalThis.crypto?.randomUUID) {
      payload.event_id = crypto.randomUUID();
    }
    state.ws.send(JSON.stringify(payload));
    return true;
  }

export function isActiveTurnMessage(msg) {
    if (!msg || !msg.turn_id) return true;
    if (!state.sync.turnId) return true;
    return state.sync.phase !== 'interrupted' && msg.turn_id === state.sync.turnId;
  }

export function handleServerWebSocketMessage(msg) {
    const type = msg.type || "unknown";

    switch (type) {
      case "stt_stream_unavailable":
        configureSpeech(false);
        break;
      case "stt_stream_result": {
        if (!state.streamingStt || !state.isMicEnabled) break;
        state.latestInterimTranscript = msg.is_final ? "" : msg.transcript;
        dom.candidateInterimTranscript.textContent = state.latestInterimTranscript;
        if (msg.is_final) handleCandidateFinalSpeech(msg.transcript);
        break;
      }
      case 'live_pressure':
        if (pressure) pressure.value = String(msg.level);
        break;
      case "session_connected": {
        state.turnCount = msg.turn_count || 0;
        dom.turnCountBadge.textContent = String(state.turnCount);
        if (msg.adaptive_metrics) renderAdaptiveProgress(msg.adaptive_metrics);
        if (msg.resuming && msg.voice_config) {
          handleServerWebSocketMessage({...msg.voice_config, type:"voice_config_updated"});
        }
        state.adaptive.deadline = msg.time_budget ? Date.now() + msg.time_budget.remaining * 1000 : null;
        if (dom.remainingTime) dom.remainingTime.textContent = "";
        state.language = msg.interview_language || "tr";
        if (dom.interviewLanguage) dom.interviewLanguage.value = state.language;
        if (state.speechRecognition && state.speechRecognition.lang !== (state.language === "en" ? "en-US" : "tr-TR")) {
          state.speechRecognition.lang = state.language === "en" ? "en-US" : "tr-TR";
          state.speechRecognition.abort();
        }
        configureSpeech(msg.streaming_stt);
        state.currentStage = msg.current_stage || "introduction";
        dom.currentStageBadge.textContent = stageLabel(state.currentStage);
        dom.interviewerStateSubtext.textContent = "Bağlantı kuruldu. İlk mesajınızı gönderin veya konuşun.";
        logTelemetry("IN", "session_connected", `stage=${state.currentStage}`);

        if (msg.resuming) {
          dom.interviewerStateSubtext.textContent = "Görüşmeye kaldığınız yerden devam edebilirsiniz.";
          break;
        }
        dom.dialogueStreamContainer.innerHTML = "";
        appendDialogueMessage({
          role: "system",
          title: "Sistem • Oturum Bağlandı",
          text: state.language === "en" ? "Welcome! Introduce yourself when you are ready." : "WebSocket bağlantısı kuruldu. Mülakatı başlatmak için kendinizi tanıtabilir veya 'Merhaba, hazırım' diyebilirsiniz.",
          badge: state.currentStage,
        });
        break;
      }

      case "interviewer_text_start": {
        state.currentStage = msg.stage || state.currentStage;
        dom.currentStageBadge.textContent = stageLabel(state.currentStage);

        if (typeof msg.turn_count === "number") {
          state.turnCount = msg.turn_count;
          dom.turnCountBadge.textContent = String(state.turnCount);
        } else {
          state.turnCount += 1;
          dom.turnCountBadge.textContent = String(state.turnCount);
        }

        if (typeof msg.interruption_count === "number") {
          state.interruptionCount = msg.interruption_count;
          dom.interruptionCountBadge.textContent = String(state.interruptionCount);
        }

        startNewSyncTurn(msg);
        if (msg.adaptive_metrics) {
          renderAdaptiveProgress(msg.adaptive_metrics);
        }
        if (msg.director_plan) {
          renderDirectorMove(msg.director_plan);
        }
        logTelemetry(
          "IN",
          "interviewer_text_start",
          `turn=${state.sync.turnId} stage=${state.currentStage} voice=${msg.voice_name || "-"} words=${state.sync.words.length}`
        );
        break;
      }

      case "interviewer_text_append": {
        if (!isActiveTurnMessage(msg)) break;
        appendStreamingSentence(msg);
        logTelemetry(
          "IN",
          "interviewer_text_append",
          `turn=${state.sync.turnId} sentence=#${msg.sentence_index} total_words=${state.sync.words.length}`
        );
        break;
      }

      case "avatar_stream_sync": {
        if (!isActiveTurnMessage(msg)) break;
        const heygen = msg.heygen || {};
        const statusText = heygen.status || "streaming";
        const isLiveHeygen = Boolean(msg.heygen_has_live_stream && !heygen.is_mock);
        state.sync.heygenHasLiveStream = isLiveHeygen;
        dom.heygenStatusBadge.textContent = isLiveHeygen
          ? `HeyGen Live: ${statusText}`
          : `Avatar Lip-Sync: Active`;
        logTelemetry(
          "IN",
          "avatar_stream_sync",
          `turn=${msg.turn_id || "-"} provider=${heygen.provider || "heygen"} live=${isLiveHeygen}`
        );
        break;
      }

      case "tts_audio_chunk": {
        if (!isActiveTurnMessage(msg)) break;
        handleIncomingTtsChunk(msg);
        break;
      }

      case "interviewer_turn_complete": {
        if (!isActiveTurnMessage(msg)) break;
        handleTurnStreamComplete(msg);
        break;
      }

      case "interviewer_interrupted":
      case "interrupt_acknowledged": {
        // Sadece aktif tur veya henüz kesilmemiş tur için UI güncelle
        const snapshot = captureAndStopInterviewerPlayback("server_interrupt");
        const partialText =
          snapshot.spokenText ||
          msg.partial_spoken_text ||
          msg.interrupted_partial_response ||
          state.currentSpokenProgress ||
          "(Henüz ilk kelime tamamlanmadan kesildi)";

        dom.interruptedAlertBanner.classList.remove("hidden");
        dom.interruptedAlertBanner.classList.add("flex");
        dom.interviewerStageCard.classList.add("interrupted-glow");
        dom.interviewerStateSubtext.textContent = "Seni dinliyor";

        if (type === "interrupt_acknowledged") {
          state.interruptionCount += 1;
          dom.interruptionCountBadge.textContent = String(state.interruptionCount);

          if (!state.sync.interruptionCardRecorded) {
            freezeDialogueCardAsInterrupted(partialText);
          }
        }

        logTelemetry(
          "IN",
          type,
          `turn=${msg.turn_id || "-"} playback=${snapshot.playbackMs}ms partial="${partialText.slice(0, 65)}"`
        );
        refreshSessionStateCounters();
        break;
      }

      case "webrtc_signal_ack": {
        dom.webrtcSignalBadge.textContent = `WebRTC: ${msg.signal_type || "ACK"}`;
        dom.webrtcSignalBadge.className =
          "text-[10px] px-2 py-0.5 rounded bg-emerald-950/90 text-emerald-300 border border-emerald-500/40 font-mono";
        logTelemetry("IN", "webrtc_signal_ack", `signal_type=${msg.signal_type}`);
        break;
      }

      case "audio_chunk_ack": {
        if (msg.vad_triggered) {
          logTelemetry("IN", "audio_chunk_ack", `VAD triggered! rms=${msg.rms_energy}`);
        }
        break;
      }

      case "stt_transcript_result": {
        const provider = msg.provider || "server_stt";
        const transcript = (msg.transcript || "").trim();
        if (dom.sttLiveBadge && !msg.is_mock) {
          dom.sttLiveBadge.textContent = `STT: ${provider}`;
        }
        logTelemetry("IN", "stt_transcript_result", `provider=${provider} text="${transcript.slice(0, 65)}"`);
        break;
      }

      case "liveavatar_event": {
        handleLiveAvatarServerEvent(msg);
        break;
      }

      case "liveavatar_pcm_ack": {
        if (msg.is_final) {
          logTelemetry(
            "IN",
            "liveavatar_pcm_ack",
            `turn=${msg.turn_id || "-"} forwarded=${msg.bytes_forwarded || 0}B final=true`
          );
        }
        break;
      }

      case "liveavatar_interrupt_ack": {
        logTelemetry("IN", "liveavatar_interrupt_ack", `status=${msg.status || "ok"}`);
        break;
      }

      case "voice_config_updated": {
        state.voice.mode = msg.voice_mode || state.voice.mode;
        state.voice.resolvedVoiceId = msg.voice_id || state.voice.resolvedVoiceId;
        state.voice.resolvedVoiceName = msg.voice_name || state.voice.resolvedVoiceName;
        state.voice.resolvedGender = msg.avatar_gender || msg.gender || state.voice.resolvedGender;
        updateActiveVoiceBadge({
          voice_name: state.voice.resolvedVoiceName,
          voice_mode: state.voice.mode,
          gender: msg.gender || state.voice.resolvedGender,
          avatar_gender: msg.avatar_gender,
        });
        logTelemetry(
          "IN",
          "voice_config_updated",
          `mode=${state.voice.mode} voice=${state.voice.resolvedVoiceName} (${(state.voice.resolvedVoiceId || "").slice(0, 10)}) avatar_gender=${msg.avatar_gender || "-"}`
        );
        break;
      }

      case "interview_config_updated": {
        if (msg.interview_preset) {
          state.interviewConfig.presetId = msg.interview_preset;
          if (dom.interviewPresetSelect) dom.interviewPresetSelect.value = msg.interview_preset;
        }
        if (msg.interviewer_persona) {
          state.interviewConfig.personaId = msg.interviewer_persona;
          if (dom.interviewerPersonaSelect) dom.interviewerPersonaSelect.value = msg.interviewer_persona;
        }
        updatePresetHintUI();
        logTelemetry(
          "IN",
          "interview_config_updated",
          `preset=${msg.interview_preset || "-"} persona=${msg.interviewer_persona || "-"}`
        );
        break;
      }

      case "jd_gap_updated": {
        if (msg.gap_analysis) {
          renderJdGapAnalysis(msg.gap_analysis);
          logTelemetry(
            "IN",
            "jd_gap_updated",
            `match=${msg.gap_analysis.match_score}% missing=${(msg.gap_analysis.missing_must_have_skills || []).length}`
          );
        }
        break;
      }

      case "adaptive_progress_update": {
        if (msg.adaptive_metrics) {
          renderAdaptiveProgress(msg.adaptive_metrics);
          logTelemetry(
            "IN",
            "adaptive_progress_update",
            `level=${msg.adaptive_metrics.difficulty_level} depth=${msg.adaptive_metrics.last_turn_depth_score} cov=${msg.adaptive_metrics.coverage_percent}%`
          );
        }
        if (msg.director_plan) {
          renderDirectorMove(msg.director_plan);
        }
        break;
      }

      case "affect_telemetry_ack": {
        break;
      }

      case "code_execution_result": {
        renderCodeExecutionOutput(msg);
        logTelemetry(
          "IN",
          "code_execution_result",
          `status=${msg.status} passed=${msg.tests_passed || 0}/${msg.tests_total || 0} dur=${msg.duration_ms || 0}ms`
        );
        break;
      }

      case "code_submission_ack": {
        logTelemetry(
          "IN",
          "code_submission_ack",
          `lang=${msg.language} lines=${msg.line_count}`
        );
        break;
      }

      case "pong": {
        logTelemetry("IN", "pong", "keepalive ok");
        break;
      }

      case "error":
      case "warning": {
        logTelemetry("IN", type.toUpperCase(), msg.detail || JSON.stringify(msg));
        break;
      }

      default: {
        logTelemetry("IN", type, JSON.stringify(msg));
      }
    }
  }

export async function refreshSessionStateCounters() {
    if (!state.sessionId) return;
    try {
      const res = await fetch(`${API_BASE}/api/v1/interviews/${state.sessionId}/state`);
      if (!res.ok) return;
      const data = await res.json();
      state.currentStage = data.current_stage || state.currentStage;
      state.interruptionCount = data.interruption_count ?? state.interruptionCount;
      state.turnCount = data.turn_count ?? state.turnCount;

      dom.currentStageBadge.textContent = stageLabel(state.currentStage);
      dom.interruptionCountBadge.textContent = String(state.interruptionCount);
      dom.turnCountBadge.textContent = String(state.turnCount);
    } catch (_) {}
  }
