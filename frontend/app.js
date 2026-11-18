/**
 * Autonomous AI Interview Simulator — Frontend Client Controller
 * Yönetilen Bileşenler:
 * 1. REST API (/api/v1/interviews, /resume/upload, /rag/search, /state)
 * 2. WebSocket (/ws/interview/{session_id}) çift yönlü gerçek zamanlı protokol
 * 3. WebRTC (getUserMedia kamera/mikrofon, RTCPeerConnection SDP Offer sinyalizasyonu)
 * 4. Web Audio API (AnalyserNode ile gerçek zamanlı RMS enerji ölçümü ve otomatik VAD Barge-In)
 * 5. MediaRecorder / Ses Paketleme (audio_chunk) & Web Speech API (SpeechRecognition tr-TR canlı STT)
 * 6. Mülakatçı TTS Ses & Kelime Kelime Canlı Altyazı (spoken_progress) + Milisaniyelik Kesme (Interrupt)
 */

(() => {
  "use strict";

  // --- API & WebSocket Taban URL Tespiti ---
  const isFileProtocol = window.location.protocol === "file:";
  const API_BASE = isFileProtocol ? "http://localhost:8000" : window.location.origin;
  const WS_BASE = isFileProtocol
    ? "ws://localhost:8000"
    : `${window.location.protocol === "https:" ? "wss:" : "ws:"}//${window.location.host}`;

  // --- Uygulama Durumu (State) ---
  const state = {
    sessionId: null,
    ws: null,
    isConnected: false,
    currentStage: "introduction",
    interruptionCount: 0,
    turnCount: 0,
    isInterviewerSpeaking: false,
    currentInterviewerFullText: "",
    currentSpokenProgress: "",
    ttsChunkCount: 0,

    // Medya & WebRTC
    mediaStream: null,
    peerConnection: null,
    isCameraEnabled: false,
    isMicEnabled: false,

    // Web Audio API & VAD
    audioContext: null,
    analyserNode: null,
    vadAnimationFrame: null,
    currentRms: 0,
    vadThreshold: 0.045, // Slider 18 -> 0.045 RMS
    lastVadTriggerTime: 0,
    vadCooldownMs: 1400,

    // MediaRecorder & Web Speech API (STT)
    mediaRecorder: null,
    speechRecognition: null,
    isSttActive: false,
    latestInterimTranscript: "",

    // Ses Çalma & Görselleştirici
    activeAudioElements: [],
    visualizerInterval: null,
  };

  // --- DOM Referansları ---
  const dom = {
    wsStatusBadge: document.getElementById("wsStatusBadge"),
    wsStatusDot: document.getElementById("wsStatusDot"),
    wsStatusText: document.getElementById("wsStatusText"),
    currentStageBadge: document.getElementById("currentStageBadge"),
    interruptionCountBadge: document.getElementById("interruptionCountBadge"),
    turnCountBadge: document.getElementById("turnCountBadge"),
    sessionIdShort: document.getElementById("sessionIdShort"),

    candidateNameInput: document.getElementById("candidateNameInput"),
    roleTitleInput: document.getElementById("roleTitleInput"),
    startSessionBtn: document.getElementById("startSessionBtn"),

    resumeFileInput: document.getElementById("resumeFileInput"),
    resumeFileNameLabel: document.getElementById("resumeFileNameLabel"),
    uploadResumeBtn: document.getElementById("uploadResumeBtn"),
    ragChunkBadge: document.getElementById("ragChunkBadge"),
    ragStatusText: document.getElementById("ragStatusText"),
    detectedSectionsContainer: document.getElementById("detectedSectionsContainer"),
    detectedSkillsContainer: document.getElementById("detectedSkillsContainer"),
    ragSearchInput: document.getElementById("ragSearchInput"),
    ragSearchBtn: document.getElementById("ragSearchBtn"),

    interviewerStageCard: document.getElementById("interviewerStageCard"),
    interviewerLiveDot: document.getElementById("interviewerLiveDot"),
    heygenStatusBadge: document.getElementById("heygenStatusBadge"),
    interviewerStateSubtext: document.getElementById("interviewerStateSubtext"),
    interruptedAlertBanner: document.getElementById("interruptedAlertBanner"),
    interviewerVisualizer: document.getElementById("interviewerVisualizer"),
    ttsChunkCounter: document.getElementById("ttsChunkCounter"),
    liveSpokenSubtitle: document.getElementById("liveSpokenSubtitle"),

    candidateStageCard: document.getElementById("candidateStageCard"),
    candidateVideo: document.getElementById("candidateVideo"),
    cameraPlaceholderOverlay: document.getElementById("cameraPlaceholderOverlay"),
    candidateMicDot: document.getElementById("candidateMicDot"),
    candidateStageName: document.getElementById("candidateStageName"),
    webrtcSignalBadge: document.getElementById("webrtcSignalBadge"),
    sttLiveBadge: document.getElementById("sttLiveBadge"),
    candidateInterimTranscript: document.getElementById("candidateInterimTranscript"),
    micLevelText: document.getElementById("micLevelText"),
    micLevelBar: document.getElementById("micLevelBar"),
    vadThresholdMarker: document.getElementById("vadThresholdMarker"),

    toggleMediaBtn: document.getElementById("toggleMediaBtn"),
    toggleCameraBtn: document.getElementById("toggleCameraBtn"),
    toggleMicBtn: document.getElementById("toggleMicBtn"),
    manualInterruptBtn: document.getElementById("manualInterruptBtn"),
    autoVadToggle: document.getElementById("autoVadToggle"),
    vadThresholdSlider: document.getElementById("vadThresholdSlider"),
    vadThresholdValueLabel: document.getElementById("vadThresholdValueLabel"),

    candidateInputBox: document.getElementById("candidateInputBox"),
    sendCandidateInputBtn: document.getElementById("sendCandidateInputBtn"),
    sendBargeInBtn: document.getElementById("sendBargeInBtn"),

    dialogueStreamContainer: document.getElementById("dialogueStreamContainer"),
    clearTranscriptBtn: document.getElementById("clearTranscriptBtn"),
    telemetryLogContainer: document.getElementById("telemetryLogContainer"),
    clearLogsBtn: document.getElementById("clearLogsBtn"),
  };

  // ============================================================================
  // 1. TELEMETRİ LOG & DİYALOG EKRANI YARDIMCILARI
  // ============================================================================

  function logTelemetry(direction, eventType, detail = "") {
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
  }

  function appendDialogueMessage({ role, title, text, badge = "", isInterrupted = false }) {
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

  function escapeHtml(str) {
    return String(str || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  // ============================================================================
  // 2. OTURUM BAŞLATMA VE WEBSOCKET BAĞLANTISI
  // ============================================================================

  async function createAndConnectSession() {
    const candidateName = dom.candidateNameInput.value.trim() || "Deniz Kaya";
    const roleTitle = dom.roleTitleInput.value.trim() || "Senior Backend & AI Engineer";

    dom.candidateStageName.textContent = `${candidateName} (Aday)`;
    dom.startSessionBtn.disabled = true;
    dom.startSessionBtn.innerHTML = `<span>⏳ Oturum Başlatılıyor...</span>`;

    try {
      const response = await fetch(`${API_BASE}/api/v1/interviews`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          candidate_name: candidateName,
          role_title: roleTitle,
          candidate_profile: { source: "studio_web_ui" },
        }),
      });

      if (!response.ok) {
        throw new Error(`HTTP ${response.status}`);
      }

      const data = await response.json();
      state.sessionId = data.session_id;
      state.currentStage = data.current_stage || "introduction";

      dom.sessionIdShort.textContent = state.sessionId.slice(0, 8) + "...";
      dom.currentStageBadge.textContent = state.currentStage;
      logTelemetry("REST", "SESSION_CREATED", `session_id=${state.sessionId} (${roleTitle})`);

      await connectWebSocket(state.sessionId);

      // Eğer kamera/mikrofon zaten açıksa WebRTC SDP Offer gönder
      if (state.mediaStream) {
        await initiateWebRTCOffer();
      }
    } catch (err) {
      logTelemetry("ERR", "SESSION_CREATE_FAILED", err.message);
      alert(`Oturum başlatılamadı: ${err.message}`);
    } finally {
      dom.startSessionBtn.disabled = false;
      dom.startSessionBtn.innerHTML = `<span>🔄 Yeni Oturum Başlat</span>`;
    }
  }

  async function connectWebSocket(sessionId) {
    if (state.ws) {
      try {
        state.ws.close();
      } catch (_) {}
    }

    const wsUrl = `${WS_BASE}/ws/interview/${sessionId}`;
    logTelemetry("WS", "CONNECTING", wsUrl);

    return new Promise((resolve) => {
      const ws = new WebSocket(wsUrl);
      state.ws = ws;

      ws.onopen = () => {
        state.isConnected = true;
        updateWsBadge(true);
        logTelemetry("WS", "CONNECTED", `Canlı bağlantı aktif (${sessionId.slice(0, 8)})`);
        resolve();
      };

      ws.onmessage = (event) => {
        try {
          const msg = JSON.parse(event.data);
          handleServerWebSocketMessage(msg);
        } catch (err) {
          logTelemetry("ERR", "WS_PARSE_ERROR", err.message);
        }
      };

      ws.onclose = () => {
        state.isConnected = false;
        updateWsBadge(false);
        setInterviewerSpeakingState(false);
        logTelemetry("WS", "DISCONNECTED", "WebSocket bağlantısı kapandı");
      };

      ws.onerror = () => {
        logTelemetry("ERR", "WS_ERROR", "WebSocket iletişim hatası");
      };
    });
  }

  function updateWsBadge(connected) {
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

  function sendWsJson(payload) {
    if (!state.ws || state.ws.readyState !== WebSocket.OPEN) {
      logTelemetry("WARN", "WS_NOT_CONNECTED", "Önce oturumu başlatın");
      return false;
    }
    state.ws.send(JSON.stringify(payload));
    return true;
  }

  // ============================================================================
  // 3. SUNUCUDAN GELEN WEBSOCKET OLAYLARINI İŞLEME
  // ============================================================================

  function handleServerWebSocketMessage(msg) {
    const type = msg.type || "unknown";

    switch (type) {
      case "session_connected": {
        state.currentStage = msg.current_stage || "introduction";
        dom.currentStageBadge.textContent = state.currentStage;
        dom.interviewerStateSubtext.textContent = "Bağlantı kuruldu. İlk mesajınızı gönderin veya konuşun.";
        logTelemetry("IN", "session_connected", `stage=${state.currentStage}`);

        // Otomatik karşılama / ilk mülakatçı turunu başlatmak için hoşgeldin tetiklemesi
        dom.dialogueStreamContainer.innerHTML = "";
        appendDialogueMessage({
          role: "system",
          title: "Sistem • Oturum Bağlandı",
          text: "WebSocket bağlantısı kuruldu. Mülakatı başlatmak için kendinizi tanıtabilir veya 'Merhaba, hazırım' diyebilirsiniz.",
          badge: state.currentStage,
        });
        break;
      }

      case "interviewer_text_start": {
        state.currentStage = msg.stage || state.currentStage;
        dom.currentStageBadge.textContent = state.currentStage;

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

        state.currentInterviewerFullText = msg.text || "";
        state.currentSpokenProgress = "";
        state.ttsChunkCount = 0;
        dom.ttsChunkCounter.textContent = "0 chunk";

        dom.interruptedAlertBanner.classList.add("hidden");
        dom.interruptedAlertBanner.classList.remove("flex");
        dom.interviewerStageCard.classList.remove("interrupted-glow");

        setInterviewerSpeakingState(true);
        dom.liveSpokenSubtitle.textContent = "Ses sentezleniyor...";
        logTelemetry("IN", "interviewer_text_start", `stage=${state.currentStage} | "${state.currentInterviewerFullText.slice(0, 65)}..."`);
        break;
      }

      case "avatar_stream_sync": {
        const heygen = msg.heygen || {};
        const statusText = heygen.status || "streaming";
        dom.heygenStatusBadge.textContent = `HeyGen: ${statusText}`;
        logTelemetry("IN", "avatar_stream_sync", `provider=${heygen.provider || "heygen"} status=${statusText}`);
        break;
      }

      case "tts_audio_chunk": {
        state.ttsChunkCount += 1;
        dom.ttsChunkCounter.textContent = `${state.ttsChunkCount} chunk`;

        if (msg.spoken_progress) {
          state.currentSpokenProgress = msg.spoken_progress;
          dom.liveSpokenSubtitle.textContent = msg.spoken_progress;
        }

        // Ses dalgası görselleştiricisini darbelet
        pulseInterviewerVisualizer();

        // Gerçek MP3/ses paketi varsa oynat
        if (msg.audio_base64) {
          playBase64AudioChunk(msg.audio_base64);
        }

        if (state.ttsChunkCount === 1 || state.ttsChunkCount % 5 === 0) {
          logTelemetry(
            "IN",
            "tts_audio_chunk",
            `chunk=#${state.ttsChunkCount} progress="${(msg.spoken_progress || "").slice(-40)}"`
          );
        }
        break;
      }

      case "interviewer_turn_complete": {
        setInterviewerSpeakingState(false);
        const finalSpoken = state.currentInterviewerFullText || state.currentSpokenProgress;
        if (finalSpoken) {
          dom.liveSpokenSubtitle.textContent = finalSpoken;
          appendDialogueMessage({
            role: "interviewer",
            title: "🤖 AI Mülakatçı",
            text: finalSpoken,
            badge: msg.stage || state.currentStage,
          });
        }
        logTelemetry("IN", "interviewer_turn_complete", `stage=${msg.stage}`);
        refreshSessionStateCounters();
        break;
      }

      case "interviewer_interrupted":
      case "interrupt_acknowledged": {
        stopAllInterviewerAudioImmediately();
        setInterviewerSpeakingState(false);

        const partialText =
          msg.partial_spoken_text ||
          msg.interrupted_partial_response ||
          state.currentSpokenProgress ||
          "(Henüz ilk kelime tamamlanmadan kesildi)";

        // Görsel kırmızı/turuncu uyarıyı aktif et
        dom.interruptedAlertBanner.classList.remove("hidden");
        dom.interruptedAlertBanner.classList.add("flex");
        dom.interviewerStageCard.classList.add("interrupted-glow");
        dom.interviewerStateSubtext.textContent = "⚡ Aday araya girdi — Mülakatçı konuşması anında kesildi!";

        if (type === "interrupt_acknowledged") {
          state.interruptionCount += 1;
          dom.interruptionCountBadge.textContent = String(state.interruptionCount);

          appendDialogueMessage({
            role: "interviewer",
            title: "⚡ Söz Kesildi (Barge-In / VAD)",
            text: `⚡ Söz Kesildi: "${partialText}..."`,
            badge: "INTERRUPTED",
            isInterrupted: true,
          });
        }

        logTelemetry("IN", type, `partial="${partialText}"`);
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

  async function refreshSessionStateCounters() {
    if (!state.sessionId) return;
    try {
      const res = await fetch(`${API_BASE}/api/v1/interviews/${state.sessionId}/state`);
      if (!res.ok) return;
      const data = await res.json();
      state.currentStage = data.current_stage || state.currentStage;
      state.interruptionCount = data.interruption_count ?? state.interruptionCount;
      state.turnCount = data.turn_count ?? state.turnCount;

      dom.currentStageBadge.textContent = state.currentStage;
      dom.interruptionCountBadge.textContent = String(state.interruptionCount);
      dom.turnCountBadge.textContent = String(state.turnCount);
    } catch (_) {}
  }

  // ============================================================================
  // 4. MÜLAKATÇI SES ÇALMA, GÖRSELLEŞTİRİCİ & ANINDA SUSTURMA (INTERRUPT)
  // ============================================================================

  function setInterviewerSpeakingState(isSpeaking) {
    state.isInterviewerSpeaking = isSpeaking;

    if (isSpeaking) {
      dom.interviewerStageCard.classList.add("speaking-glow");
      dom.interviewerLiveDot.className =
        "absolute -bottom-0.5 -right-0.5 w-3 h-3 rounded-full bg-indigo-400 animate-ping border-2 border-slate-950";
      dom.interviewerStateSubtext.textContent = "🔊 Mülakatçı konuşuyor (Söz kesilebilir / Interruptible)...";
      startVisualizerLoop();
    } else {
      dom.interviewerStageCard.classList.remove("speaking-glow");
      dom.interviewerLiveDot.className =
        "absolute -bottom-0.5 -right-0.5 w-3 h-3 rounded-full bg-emerald-400 border-2 border-slate-950";
      resetVisualizerBars();
      stopVisualizerLoop();
    }
  }

  function pulseInterviewerVisualizer() {
    const bars = dom.interviewerVisualizer.querySelectorAll(".wave-bar");
    bars.forEach((bar) => {
      const randomHeight = Math.floor(Math.random() * 28) + 6;
      bar.style.height = `${randomHeight}px`;
    });
  }

  function startVisualizerLoop() {
    stopVisualizerLoop();
    state.visualizerInterval = setInterval(() => {
      if (state.isInterviewerSpeaking) {
        pulseInterviewerVisualizer();
      }
    }, 95);
  }

  function stopVisualizerLoop() {
    if (state.visualizerInterval) {
      clearInterval(state.visualizerInterval);
      state.visualizerInterval = null;
    }
  }

  function resetVisualizerBars() {
    const bars = dom.interviewerVisualizer.querySelectorAll(".wave-bar");
    bars.forEach((bar, idx) => {
      bar.style.height = `${(idx % 3) * 4 + 6}px`;
    });
  }

  function playBase64AudioChunk(base64Data) {
    try {
      // Simülasyon paketleri "ID3_SIMULATED_MP3_CHUNK_" ile başlar; gerçek MP3 verisi ise Audio ile çalınır
      const decodedPreview = atob(base64Data.slice(0, 40));
      if (decodedPreview.startsWith("ID3_SIMULATED_MP3_CHUNK_")) {
        return;
      }
      const audio = new Audio(`data:audio/mpeg;base64,${base64Data}`);
      state.activeAudioElements.push(audio);
      audio.onended = () => {
        state.activeAudioElements = state.activeAudioElements.filter((a) => a !== audio);
      };
      audio.play().catch(() => {});
    } catch (_) {}
  }

  function stopAllInterviewerAudioImmediately() {
    // 1. HTML5 Audio elementlerini durdur
    state.activeAudioElements.forEach((audio) => {
      try {
        audio.pause();
        audio.currentTime = 0;
      } catch (_) {}
    });
    state.activeAudioElements = [];

    // 2. Tarayıcı SpeechSynthesis varsa anında iptal et
    if ("speechSynthesis" in window) {
      try {
        window.speechSynthesis.cancel();
      } catch (_) {}
    }

    resetVisualizerBars();
  }

  // ============================================================================
  // 5. PDF ÖZGEÇMİŞ (CV) YÜKLEME & PGVECTOR RAG ENTEGRASYONU
  // ============================================================================

  async function uploadResumePdf() {
    const file = dom.resumeFileInput.files && dom.resumeFileInput.files[0];
    if (!file) {
      alert("Lütfen önce bir PDF özgeçmiş (.pdf) dosyası seçin.");
      return;
    }

    // Oturum henüz başlatılmadıysa otomatik başlat
    if (!state.sessionId) {
      await createAndConnectSession();
      if (!state.sessionId) return;
    }

    dom.uploadResumeBtn.disabled = true;
    dom.uploadResumeBtn.innerHTML = `<span>⏳ PDF Ayrıştırılıyor & pgvector'e Kaydediliyor...</span>`;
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

      logTelemetry(
        "REST",
        "RESUME_UPLOADED",
        `chunks=${data.chunks_stored} sections=[${(data.detected_sections || []).join(", ")}] skills=${(data.detected_skills || []).length}`
      );

      appendDialogueMessage({
        role: "system",
        title: "📄 Özgeçmiş (CV) pgvector RAG Veritabanına Kaydedildi",
        text: `${data.filename} başarıyla ayrıştırıldı (${data.chunks_stored} semantik parça). Tespit edilen yetkinlikler: ${(data.detected_skills || []).slice(0, 12).join(", ") || "Genel"}.`,
        badge: "pgvector RAG",
      });
    } catch (err) {
      dom.ragStatusText.textContent = "Yükleme Hatası";
      dom.ragStatusText.className = "text-red-400 font-semibold";
      logTelemetry("ERR", "RESUME_UPLOAD_ERROR", err.message);
      alert(`CV Yükleme Hatası: ${err.message}`);
    } finally {
      dom.uploadResumeBtn.disabled = false;
      dom.uploadResumeBtn.innerHTML = `<span>📥 2. CV Yükle & pgvector'e Kaydet</span>`;
    }
  }

  function renderBadges(container, items, colorClasses) {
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

  async function runRagSemanticSearch() {
    const query = dom.ragSearchInput.value.trim();
    if (!query) return;
    if (!state.sessionId) {
      alert("Önce oturumu başlatın ve bir CV yükleyin.");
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
          title: `🔍 pgvector RAG Sonucu ("${query}")`,
          text: preview,
          badge: `${data.results_count} Eşleşme`,
        });
      } else {
        appendDialogueMessage({
          role: "system",
          title: `🔍 pgvector RAG Sonucu ("${query}")`,
          text: "Eşleşen özgeçmiş parçası bulunamadı. Önce PDF CV yüklediğinizden emin olun.",
          badge: "0 Eşleşme",
        });
      }
    } catch (err) {
      logTelemetry("ERR", "RAG_SEARCH_ERROR", err.message);
    }
  }

  // ============================================================================
  // 6. WEBRTC KAMERA, MİKROFON, WEB AUDIO API VAD & SES PAKETLEME
  // ============================================================================

  async function toggleCameraAndMicrophone() {
    if (state.mediaStream) {
      stopMediaDevices();
      return;
    }

    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        video: { width: { ideal: 1280 }, height: { ideal: 720 }, facingMode: "user" },
        audio: {
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
        },
      });

      state.mediaStream = stream;
      state.isCameraEnabled = true;
      state.isMicEnabled = true;

      dom.candidateVideo.srcObject = stream;
      dom.cameraPlaceholderOverlay.classList.add("hidden");

      dom.toggleMediaBtn.innerHTML = `<span>⏹️ Medyayı Kapat</span>`;
      dom.toggleMediaBtn.className =
        "px-3 py-2 rounded-xl bg-rose-600 hover:bg-rose-500 text-white text-xs font-semibold transition flex items-center gap-1.5 cursor-pointer";

      dom.toggleCameraBtn.disabled = false;
      dom.toggleMicBtn.disabled = false;
      dom.candidateMicDot.className = "w-2.5 h-2.5 rounded-full bg-emerald-400 animate-pulse";

      logTelemetry("MEDIA", "GET_USER_MEDIA", "Kamera ve mikrofon akışı başlatıldı");

      // 1. Web Audio API ile gerçek zamanlı RMS ve VAD analizi başlat
      setupWebAudioVadAnalyser(stream);

      // 2. WebRTC PeerConnection SDP Offer sinyalizasyonunu başlat
      if (state.isConnected) {
        await initiateWebRTCOffer();
      }

      // 3. MediaRecorder ile ses paketlerini (audio_chunk) akıt
      startAudioChunkStreamer(stream);

      // 4. Tarayıcı Web Speech API (SpeechRecognition) canlı STT başlat
      startBrowserSpeechRecognition();
    } catch (err) {
      logTelemetry("ERR", "MEDIA_ACCESS_DENIED", err.message);
      alert(`Kamera/Mikrofon erişimi sağlanamadı: ${err.message}`);
    }
  }

  function stopMediaDevices() {
    if (state.vadAnimationFrame) {
      cancelAnimationFrame(state.vadAnimationFrame);
      state.vadAnimationFrame = null;
    }
    if (state.audioContext) {
      state.audioContext.close().catch(() => {});
      state.audioContext = null;
    }
    if (state.mediaRecorder && state.mediaRecorder.state !== "inactive") {
      try {
        state.mediaRecorder.stop();
      } catch (_) {}
    }
    stopBrowserSpeechRecognition();

    if (state.peerConnection) {
      try {
        state.peerConnection.close();
      } catch (_) {}
      state.peerConnection = null;
    }

    if (state.mediaStream) {
      state.mediaStream.getTracks().forEach((t) => t.stop());
      state.mediaStream = null;
    }

    dom.candidateVideo.srcObject = null;
    dom.cameraPlaceholderOverlay.classList.remove("hidden");
    dom.toggleMediaBtn.innerHTML = `<span>🎥 Kamera & Mikrofon Başlat</span>`;
    dom.toggleMediaBtn.className =
      "px-3 py-2 rounded-xl bg-emerald-600 hover:bg-emerald-500 text-white text-xs font-semibold transition flex items-center gap-1.5 shadow-lg shadow-emerald-600/20 cursor-pointer";

    dom.toggleCameraBtn.disabled = true;
    dom.toggleMicBtn.disabled = true;
    dom.candidateMicDot.className = "w-2.5 h-2.5 rounded-full bg-slate-500";
    dom.micLevelBar.style.width = "0%";
    dom.micLevelText.textContent = "0.000 RMS";

    logTelemetry("MEDIA", "STOPPED", "Kamera ve mikrofon kapatıldı");
  }

  async function initiateWebRTCOffer() {
    if (!state.mediaStream || !state.isConnected) return;

    try {
      if (state.peerConnection) {
        state.peerConnection.close();
      }
      const pc = new RTCPeerConnection({
        iceServers: [{ urls: "stun:stun.l.google.com:19302" }],
      });
      state.peerConnection = pc;

      state.mediaStream.getTracks().forEach((track) => {
        pc.addTrack(track, state.mediaStream);
      });

      pc.onicecandidate = (event) => {
        if (event.candidate && state.isConnected) {
          sendWsJson({
            type: "webrtc_signal",
            signal_type: "ice_candidate",
            candidate: event.candidate.candidate,
          });
        }
      };

      const offer = await pc.createOffer();
      await pc.setLocalDescription(offer);

      sendWsJson({
        type: "webrtc_signal",
        signal_type: "offer",
        sdp: offer.sdp,
      });

      dom.webrtcSignalBadge.textContent = "WebRTC: Offer Sent";
      logTelemetry("OUT", "webrtc_signal", "SDP Offer gönderildi");
    } catch (err) {
      logTelemetry("ERR", "WEBRTC_OFFER_ERROR", err.message);
    }
  }

  function setupWebAudioVadAnalyser(stream) {
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    if (!AudioCtx) return;

    const audioCtx = new AudioCtx();
    state.audioContext = audioCtx;
    const source = audioCtx.createMediaStreamSource(stream);
    const analyser = audioCtx.createAnalyser();
    analyser.fftSize = 512;
    analyser.smoothingTimeConstant = 0.35;
    source.connect(analyser);
    state.analyserNode = analyser;

    const dataArray = new Float32Array(analyser.fftSize);

    function measureRmsLoop() {
      if (!state.analyserNode) return;
      state.analyserNode.getFloatTimeDomainData(dataArray);

      let sumSquares = 0;
      for (let i = 0; i < dataArray.length; i++) {
        sumSquares += dataArray[i] * dataArray[i];
      }
      const rms = Math.sqrt(sumSquares / dataArray.length);
      state.currentRms = rms;

      // Bar yüzdesi (0.25 RMS -> %100 tam ölçek)
      const pct = Math.min(100, Math.round((rms / 0.25) * 100));
      dom.micLevelBar.style.width = `${pct}%`;
      dom.micLevelText.textContent = `${rms.toFixed(3)} RMS`;

      if (rms > state.vadThreshold && state.isMicEnabled) {
        dom.candidateStageCard.classList.add("candidate-speaking-glow");
      } else {
        dom.candidateStageCard.classList.remove("candidate-speaking-glow");
      }

      // OTOMATİK VAD SÖZ KESME (BARGE-IN) KONTROLÜ:
      // Mülakatçı o sırada konuşuyorsa ve adayın mikrofon RMS enerjisi VAD eşiğini aşarsa
      const now = performance.now();
      if (
        dom.autoVadToggle.checked &&
        state.isMicEnabled &&
        state.isInterviewerSpeaking &&
        rms > state.vadThreshold &&
        now - state.lastVadTriggerTime > state.vadCooldownMs
      ) {
        state.lastVadTriggerTime = now;
        triggerImmediateVadBargeIn("auto_mic_vad", rms);
      }

      state.vadAnimationFrame = requestAnimationFrame(measureRmsLoop);
    }

    state.vadAnimationFrame = requestAnimationFrame(measureRmsLoop);
  }

  function triggerImmediateVadBargeIn(sourceReason = "manual_vad", rmsValue = 0) {
    // 1. İstemci tarafındaki TTS/ses çalmasını milisaniyesinde sustur
    stopAllInterviewerAudioImmediately();
    setInterviewerSpeakingState(false);

    // 2. Sunucuya vad_speech_start sinyalini gönder
    if (state.isConnected) {
      sendWsJson({
        type: "vad_speech_start",
        reason: sourceReason,
        rms_energy: Number(rmsValue.toFixed(4)),
      });
      logTelemetry("OUT", "vad_speech_start", `reason=${sourceReason} rms=${rmsValue.toFixed(3)}`);
    }
  }

  function startAudioChunkStreamer(stream) {
    if (typeof MediaRecorder === "undefined") return;
    const audioTracks = stream.getAudioTracks();
    if (audioTracks.length === 0) return;

    const audioOnlyStream = new MediaStream([audioTracks[0]]);
    let recorder;
    try {
      recorder = new MediaRecorder(audioOnlyStream);
    } catch (_) {
      return;
    }

    state.mediaRecorder = recorder;
    recorder.ondataavailable = (event) => {
      if (!event.data || event.data.size === 0 || !state.isConnected || !state.isMicEnabled) return;

      // Sadece ses enerjisi anlamlı bir seviyedeyken paket gönder (gereksiz sessizlik trafiğini önle)
      if (state.currentRms < 0.008) return;

      const reader = new FileReader();
      reader.onloadend = () => {
        const base64String = (reader.result || "").toString().split(",")[1] || "";
        if (!base64String) return;
        sendWsJson({
          type: "audio_chunk",
          audio_base64: base64String.slice(0, 512), // Hafif telemetri/PCM paketi
          rms_energy: Number(state.currentRms.toFixed(4)),
          vad_triggered: state.currentRms > state.vadThreshold && state.isInterviewerSpeaking,
          is_final: false,
        });
      };
      reader.readAsDataURL(event.data);
    };

    try {
      recorder.start(1200);
    } catch (_) {}
  }

  // ============================================================================
  // 7. TARAYICI WEB SPEECH API (CANLI TÜRKÇE STT)
  // ============================================================================

  function startBrowserSpeechRecognition() {
    const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SpeechRec) {
      dom.sttLiveBadge.textContent = "STT Desteklenmiyor";
      return;
    }

    const recognition = new SpeechRec();
    recognition.lang = "tr-TR";
    recognition.continuous = true;
    recognition.interimResults = true;

    recognition.onstart = () => {
      state.isSttActive = true;
      dom.sttLiveBadge.textContent = "🎙️ Canlı STT Aktif (tr-TR)";
      dom.sttLiveBadge.className =
        "text-[10px] px-2 py-0.5 rounded bg-emerald-950/90 text-emerald-300 border border-emerald-500/40 font-semibold";
    };

    recognition.onresult = (event) => {
      let interimText = "";
      let finalText = "";

      for (let i = event.resultIndex; i < event.results.length; i++) {
        const transcriptPiece = event.results[i][0].transcript;
        if (event.results[i].isFinal) {
          finalText += transcriptPiece;
        } else {
          interimText += transcriptPiece;
        }
      }

      if (interimText.trim()) {
        state.latestInterimTranscript = interimText.trim();
        dom.candidateInterimTranscript.textContent = `🗣️ "${state.latestInterimTranscript}..."`;

        // Eğer mülakatçı konuşurken aday anlamlı bir kelime söylediyse anında sözünü kes
        if (state.isInterviewerSpeaking && dom.autoVadToggle.checked) {
          triggerImmediateVadBargeIn("stt_interim_speech", state.currentRms);
        }
      }

      if (finalText.trim()) {
        const cleanedFinal = finalText.trim();
        dom.candidateInterimTranscript.textContent = "";
        state.latestInterimTranscript = "";
        handleCandidateFinalSpeech(cleanedFinal);
      }
    };

    recognition.onerror = () => {};
    recognition.onend = () => {
      // Mikrofon hala açıksa kesintisiz devam et
      if (state.mediaStream && state.isMicEnabled) {
        try {
          recognition.start();
        } catch (_) {}
      } else {
        state.isSttActive = false;
        dom.sttLiveBadge.textContent = "STT Kapalı";
      }
    };

    state.speechRecognition = recognition;
    try {
      recognition.start();
    } catch (_) {}
  }

  function stopBrowserSpeechRecognition() {
    if (state.speechRecognition) {
      try {
        state.speechRecognition.onend = null;
        state.speechRecognition.stop();
      } catch (_) {}
      state.speechRecognition = null;
    }
    state.isSttActive = false;
    dom.sttLiveBadge.textContent = "STT Kapalı";
    dom.sttLiveBadge.className =
      "text-[10px] px-2 py-0.5 rounded bg-slate-900/90 text-slate-400 border border-slate-700 font-medium";
  }

  function handleCandidateFinalSpeech(transcriptText) {
    if (!transcriptText) return;

    appendDialogueMessage({
      role: "candidate",
      title: `🧑 ${dom.candidateNameInput.value || "Aday"} (Mikrofon STT)`,
      text: transcriptText,
      badge: "Canlı Ses",
    });

    if (state.isConnected) {
      sendWsJson({
        type: "audio_chunk",
        transcript: transcriptText,
        is_final: true,
        rms_energy: Number(state.currentRms.toFixed(4)),
      });
      logTelemetry("OUT", "audio_chunk (final_stt)", `"${transcriptText}"`);
    }
  }

  // ============================================================================
  // 8. ADAY METİN GÖNDERİMİ VE MANUEL BARGE-IN KONTROLLERİ
  // ============================================================================

  async function sendCandidateText(asBargeIn = false) {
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

    appendDialogueMessage({
      role: "candidate",
      title: `🧑 ${dom.candidateNameInput.value || "Aday"}`,
      text: text,
      badge: asBargeIn ? "⚡ Barge-In" : "Yanıt",
    });

    if (asBargeIn || state.isInterviewerSpeaking) {
      stopAllInterviewerAudioImmediately();
      setInterviewerSpeakingState(false);

      sendWsJson({
        type: "interrupt",
        text: text,
      });
      logTelemetry("OUT", "interrupt (with_barge_in_text)", `"${text}"`);
    } else {
      sendWsJson({
        type: "candidate_input",
        text: text,
      });
      logTelemetry("OUT", "candidate_input", `"${text}"`);
    }
  }

  // ============================================================================
  // 9. EVENT LISTENER BAĞLANTILARI
  // ============================================================================

  dom.startSessionBtn.addEventListener("click", createAndConnectSession);

  dom.resumeFileInput.addEventListener("change", () => {
    const file = dom.resumeFileInput.files && dom.resumeFileInput.files[0];
    if (file) {
      dom.resumeFileNameLabel.textContent = `📄 Seçilen: ${file.name} (${(file.size / 1024).toFixed(1)} KB)`;
      dom.resumeFileNameLabel.className = "text-xs font-semibold text-cyan-300";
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
    dom.toggleCameraBtn.textContent = state.isCameraEnabled ? "📷 Kamera Açık" : "🚫 Kamera Kapalı";
    dom.cameraPlaceholderOverlay.classList.toggle("hidden", state.isCameraEnabled);
  });

  dom.toggleMicBtn.addEventListener("click", () => {
    if (!state.mediaStream) return;
    const audioTrack = state.mediaStream.getAudioTracks()[0];
    if (!audioTrack) return;
    state.isMicEnabled = !audioTrack.enabled;
    audioTrack.enabled = state.isMicEnabled;
    dom.toggleMicBtn.textContent = state.isMicEnabled ? "🎙️ Mikrofon Açık" : "🔇 Mikrofon Sessiz";
    dom.candidateMicDot.className = state.isMicEnabled
      ? "w-2.5 h-2.5 rounded-full bg-emerald-400 animate-pulse"
      : "w-2.5 h-2.5 rounded-full bg-rose-500";
  });

  dom.manualInterruptBtn.addEventListener("click", () => {
    if (!state.isConnected) {
      alert("Söz kesme sinyalini test etmek için önce oturumu başlatın.");
      return;
    }
    triggerImmediateVadBargeIn("manual_emergency_button", state.currentRms);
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
  });

  // Başlangıç telemetri kaydı
  logTelemetry("SYS", "STUDIO_READY", `API=${API_BASE} | WS=${WS_BASE}`);
})();
