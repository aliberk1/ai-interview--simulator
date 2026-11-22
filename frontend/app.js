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

    // Web Audio API & Akıllı Speech-Band Hysteresis VAD
    audioContext: null,
    analyserNode: null,
    vadAnimationFrame: null,
    currentRms: 0,
    vadThreshold: 0.045, // Slider 18 -> 0.045 RMS
    vadSpeechFrames: 0,
    vadConfirmedSpeaking: false,
    vadSpeechBandRatio: 0,
    lastSpeechWallMs: 0,
    lastVadTriggerTime: 0,
    vadCooldownMs: 1400,

    // MediaRecorder & Web Speech API (Hibrit STT)
    mediaRecorder: null,
    recorderMimeType: "audio/webm",
    utteranceAudioBlobs: [],
    speechRecognition: null,
    isSttActive: false,
    latestInterimTranscript: "",

    // Ses Çalma & Master Audio Clock A/V/T Senkronizasyon Motoru
    playbackAudioCtx: null,
    playbackMediaSourceNode: null,
    playbackAnalyser: null,
    playbackFreqData: null,

    // HeyGen LiveAvatar (LiveKit WebRTC + LITE PCM 24kHz) Durumu
    liveavatar: {
      connected: false,
      connecting: false,
      room: null,
      liveavatarSessionId: null,
      avatarId: null,
      defaultAvatarId: "",
      avatarsList: [],
      avatarsById: {},
      audioCtx: null,
      analyser: null,
      freqData: null,
      remoteStream: null,
      speakingActive: false,
    },

    // Otomatik Avatar ↔ ElevenLabs Ses Eşleştirme & Canlı Ses Seçimi Durumu
    voice: {
      mode: "auto", // "auto" | "manual"
      selectedVoiceId: "",
      resolvedVoiceId: "JBFqnCBsd6RMkjVDRZzb",
      resolvedVoiceName: "George",
      resolvedGender: "unknown",
      defaultVoiceId: "JBFqnCBsd6RMkjVDRZzb",
      defaultFemaleVoiceId: "EXAVITQu4vr4xnSDxMaL",
      defaultMaleVoiceId: "JBFqnCBsd6RMkjVDRZzb",
      presets: [
        { voice_id: "EXAVITQu4vr4xnSDxMaL", name: "Sarah", gender: "female", style: "Doğal, profesyonel" },
        { voice_id: "cgSgspJ2msm6clMCkdW9", name: "Jessica", gender: "female", style: "Canlı, anlaşılır" },
        { voice_id: "Xb7hH8MSUJpSbSDYk0k2", name: "Alice", gender: "female", style: "Net, kurumsal" },
        { voice_id: "JBFqnCBsd6RMkjVDRZzb", name: "George", gender: "male", style: "Otoriter, tok" },
        { voice_id: "nPczCjzI2devNBz1zQrb", name: "Brian", gender: "male", style: "Sakin, derin" },
        { voice_id: "iP95p4xoKVk53GoZ742B", name: "Chris", gender: "male", style: "Doğal, konuşkan" },
      ],
    },

    // Rol Şablonu, Mülakatçı Kişiliği & İş İlanı (JD) Boşluk Analizi Durumu
    interviewConfig: {
      presetId: "backend_senior",
      personaId: "standard",
      presetsById: {},
      personasById: {},
      latestGapAnalysis: null,
      lastAutoRoleTitle: "Senior Backend & AI Engineer",
    },

    // Adaptif Zorluk Motoru & Canlı Süre Sayacı Durumu (Aşama 9)
    adaptive: {
      mode: "auto",
      level: "senior",
      metrics: null,
      timerElapsedSec: 0,
      timerRunning: false,
      timerIntervalId: null,
    },

    // Canlı Kodlama Sandbox & Hazır Görevler Durumu (Aşama 10)
    coding: {
      challengesById: {},
      selectedChallengeId: "",
      lastExecutionResult: null,
    },

    // Session Replay & Yapay Zeka Koçluğu Durumu (Aşama 12)
    replay: {
      sessionId: null,
      payload: null,
      currentIdx: 0,
      playing: false,
      timerId: null,
      actionPlan: [],
    },

    // Aktif Mülakatçı Turu Senkron Durumu
    sync: {
      turnId: null,
      stage: "introduction",
      phase: "idle", // "idle" | "buffering" | "playing" | "completed" | "interrupted"
      syncSource: "idle", // "elevenlabs_alignment" | "elevenlabs_stream" | "browser_tts" | "liveavatar_pcm_sync"
      isMockStream: false,
      heygenHasLiveStream: false,
      routedToLiveAvatar: false,
      liveavatarClientPcmBridge: false,
      liveavatarStartFallbackTimer: null,
      serverStreamComplete: false,

      fullText: "",
      words: [],
      wordWeights: [],
      wordTimings: [],
      wordCharStarts: [],
      totalDurationMs: 0,

      // MSE + Blob Ses Yönetimi
      mediaSource: null,
      sourceBuffer: null,
      mediaSourceUrl: null,
      mseQueue: [],
      mseFailed: false,
      mseStartedPlayback: false,
      allAudioChunks: [],

      // Oynatma Saati ve İlerleme
      rafId: null,
      currentPlaybackMs: 0,
      playbackStartWallMs: 0,
      lastRenderedWordIdx: -1,
      spokenText: "",
      lastHeartbeatWallMs: 0,

      // Browser SpeechSynthesis Fallback
      utterance: null,
      browserTtsBoundaryIdx: -1,
      browserTtsEstDurationMs: 0,
      browserTtsStarted: false,
      browserTtsBoundarySeen: false,

      // Avatar Lip-Sync & Göz Kırpma
      smoothedMouth: 0,
      nextBlinkWallMs: 0,
      blinkUntilWallMs: 0,

      // Sağ Panel Canlı Diyalog Kartı Referansı
      dialogueCardEl: null,
      dialogueCardTextEl: null,
      dialogueCardTitleEl: null,
      dialogueCardBadgeEl: null,
      interruptionCardRecorded: false,
    },
  };

  // --- DOM Referansları ---
  const dom = {
    wsStatusBadge: document.getElementById("wsStatusBadge"),
    wsStatusDot: document.getElementById("wsStatusDot"),
    wsStatusText: document.getElementById("wsStatusText"),
    currentStageBadge: document.getElementById("currentStageBadge"),
    headerDifficultyBadge: document.getElementById("headerDifficultyBadge"),
    toggleTimerBtn: document.getElementById("toggleTimerBtn"),
    interviewTimerBadge: document.getElementById("interviewTimerBadge"),
    adaptiveDifficultySelect: document.getElementById("adaptiveDifficultySelect"),
    stageStepperContainer: document.getElementById("stageStepperContainer"),
    depthScoreLabel: document.getElementById("depthScoreLabel"),
    depthScoreBar: document.getElementById("depthScoreBar"),
    adaptationReasonText: document.getElementById("adaptationReasonText"),
    topicCoverageBadge: document.getElementById("topicCoverageBadge"),
    topicCoverageContainer: document.getElementById("topicCoverageContainer"),
    interruptionCountBadge: document.getElementById("interruptionCountBadge"),
    turnCountBadge: document.getElementById("turnCountBadge"),
    sessionIdShort: document.getElementById("sessionIdShort"),

    candidateNameInput: document.getElementById("candidateNameInput"),
    roleTitleInput: document.getElementById("roleTitleInput"),
    interviewPresetSelect: document.getElementById("interviewPresetSelect"),
    interviewerPersonaSelect: document.getElementById("interviewerPersonaSelect"),
    presetDescriptionHint: document.getElementById("presetDescriptionHint"),
    startSessionBtn: document.getElementById("startSessionBtn"),

    jobDescriptionInput: document.getElementById("jobDescriptionInput"),
    fillSampleJdBtn: document.getElementById("fillSampleJdBtn"),
    analyzeJdBtn: document.getElementById("analyzeJdBtn"),
    jdMatchScoreBadge: document.getElementById("jdMatchScoreBadge"),
    jdGapResultPanel: document.getElementById("jdGapResultPanel"),
    jdMatchLevelText: document.getElementById("jdMatchLevelText"),
    jdMatchProgressBar: document.getElementById("jdMatchProgressBar"),
    jdGapSummaryText: document.getElementById("jdGapSummaryText"),
    jdMatchedSkillsContainer: document.getElementById("jdMatchedSkillsContainer"),
    jdMissingSkillsContainer: document.getElementById("jdMissingSkillsContainer"),
    jdProbeQuestionsWrapper: document.getElementById("jdProbeQuestionsWrapper"),
    jdProbeQuestionsList: document.getElementById("jdProbeQuestionsList"),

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
    interviewerAudioEl: document.getElementById("interviewerAudioEl"),
    liveavatarAudioEl: document.getElementById("liveavatarAudioEl"),
    liveavatarVideoStage: document.getElementById("liveavatarVideoStage"),
    svgAvatarContainer: document.getElementById("svgAvatarContainer"),
    heygenAvatarVideo: document.getElementById("heygenAvatarVideo"),
    interviewerAvatarSvg: document.getElementById("interviewerAvatarSvg"),
    avatarPulseRing: document.getElementById("avatarPulseRing"),
    avatarGlowRing: document.getElementById("avatarGlowRing"),
    avatarHeadGroup: document.getElementById("avatarHeadGroup"),
    avatarLeftEye: document.getElementById("avatarLeftEye"),
    avatarRightEye: document.getElementById("avatarRightEye"),
    avatarMouthOpen: document.getElementById("avatarMouthOpen"),
    avatarMouthLipHighlight: document.getElementById("avatarMouthLipHighlight"),
    interviewerVisualizer: document.getElementById("interviewerVisualizer"),
    syncModeBadge: document.getElementById("syncModeBadge"),
    syncClockLabel: document.getElementById("syncClockLabel"),
    syncWordCounter: document.getElementById("syncWordCounter"),
    syncProgressBar: document.getElementById("syncProgressBar"),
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
    vadStateBadge: document.getElementById("vadStateBadge"),

    toggleMediaBtn: document.getElementById("toggleMediaBtn"),
    toggleCameraBtn: document.getElementById("toggleCameraBtn"),
    toggleMicBtn: document.getElementById("toggleMicBtn"),
    manualInterruptBtn: document.getElementById("manualInterruptBtn"),
    autoVadToggle: document.getElementById("autoVadToggle"),
    hybridServerSttToggle: document.getElementById("hybridServerSttToggle"),
    vadThresholdSlider: document.getElementById("vadThresholdSlider"),
    vadThresholdValueLabel: document.getElementById("vadThresholdValueLabel"),

    candidateInputBox: document.getElementById("candidateInputBox"),
    sendCandidateInputBtn: document.getElementById("sendCandidateInputBtn"),
    sendBargeInBtn: document.getElementById("sendBargeInBtn"),

    dialogueStreamContainer: document.getElementById("dialogueStreamContainer"),
    clearTranscriptBtn: document.getElementById("clearTranscriptBtn"),
    telemetryLogContainer: document.getElementById("telemetryLogContainer"),
    clearLogsBtn: document.getElementById("clearLogsBtn"),

    openReportModalBtn: document.getElementById("openReportModalBtn"),
    reportModal: document.getElementById("reportModal"),
    reportModalSubtitle: document.getElementById("reportModalSubtitle"),
    reportModalBody: document.getElementById("reportModalBody"),
    closeReportModalBtn: document.getElementById("closeReportModalBtn"),
    downloadReportMdBtn: document.getElementById("downloadReportMdBtn"),
    downloadReportJsonBtn: document.getElementById("downloadReportJsonBtn"),
    printReportBtn: document.getElementById("printReportBtn"),

    openAnalyticsModalBtn: document.getElementById("openAnalyticsModalBtn"),
    analyticsModal: document.getElementById("analyticsModal"),
    closeAnalyticsModalBtn: document.getElementById("closeAnalyticsModalBtn"),
    refreshAnalyticsBtn: document.getElementById("refreshAnalyticsBtn"),
    analyticsModalBody: document.getElementById("analyticsModalBody"),

    openReplayModalBtn: document.getElementById("openReplayModalBtn"),
    replayModal: document.getElementById("replayModal"),
    replayModalSubtitle: document.getElementById("replayModalSubtitle"),
    replayPrevBtn: document.getElementById("replayPrevBtn"),
    replayPlayToggleBtn: document.getElementById("replayPlayToggleBtn"),
    replayNextBtn: document.getElementById("replayNextBtn"),
    replayVoiceToggle: document.getElementById("replayVoiceToggle"),
    coachAllTurnsBtn: document.getElementById("coachAllTurnsBtn"),
    closeReplayModalBtn: document.getElementById("closeReplayModalBtn"),
    replayTimelineBar: document.getElementById("replayTimelineBar"),
    replayModalBody: document.getElementById("replayModalBody"),

    refreshSessionsBtn: document.getElementById("refreshSessionsBtn"),
    pastSessionsList: document.getElementById("pastSessionsList"),

    liveavatarSelect: document.getElementById("liveavatarSelect"),
    ttsVoiceSelect: document.getElementById("ttsVoiceSelect"),
    customVoiceIdWrapper: document.getElementById("customVoiceIdWrapper"),
    customVoiceIdInput: document.getElementById("customVoiceIdInput"),
    applyCustomVoiceBtn: document.getElementById("applyCustomVoiceBtn"),
    activeVoiceBadge: document.getElementById("activeVoiceBadge"),
    connectHeygenBtn: document.getElementById("connectHeygenBtn"),
    toggleCodeEditorBtn: document.getElementById("toggleCodeEditorBtn"),
    codeEditorPanel: document.getElementById("codeEditorPanel"),
    codingChallengeSelect: document.getElementById("codingChallengeSelect"),
    challengePromptBox: document.getElementById("challengePromptBox"),
    codeLanguageSelect: document.getElementById("codeLanguageSelect"),
    codeNotesInput: document.getElementById("codeNotesInput"),
    codeEditorTextarea: document.getElementById("codeEditorTextarea"),
    runCodeSandboxBtn: document.getElementById("runCodeSandboxBtn"),
    submitCodeBtn: document.getElementById("submitCodeBtn"),
    codeExecutionOutputPanel: document.getElementById("codeExecutionOutputPanel"),
    codeExecStatusBadge: document.getElementById("codeExecStatusBadge"),
    codeExecDurationLabel: document.getElementById("codeExecDurationLabel"),
    codeExecTestsContainer: document.getElementById("codeExecTestsContainer"),
    codeExecConsoleOutput: document.getElementById("codeExecConsoleOutput"),

    // 2 Aşamalı Sade Akış (Lobi → Mülakat Odası + Açılır Çekmece) & Erişilebilirlik
    centerStageColumn: document.getElementById("centerStageColumn"),
    openShortcutsModalBtn: document.getElementById("openShortcutsModalBtn"),
    shortcutsModal: document.getElementById("shortcutsModal"),
    closeShortcutsModalBtn: document.getElementById("closeShortcutsModalBtn"),
    telemetryCountBadge: document.getElementById("telemetryCountBadge"),
    toastContainer: document.getElementById("toastContainer"),

    lobbyView: document.getElementById("lobbyView"),
    roomView: document.getElementById("roomView"),
    roomHeaderMeta: document.getElementById("roomHeaderMeta"),
    roomRolePill: document.getElementById("roomRolePill"),
    roomCvActiveBadge: document.getElementById("roomCvActiveBadge"),
    roomCvActiveLabel: document.getElementById("roomCvActiveLabel"),
    backToLobbyBtn: document.getElementById("backToLobbyBtn"),
    resumeDropZone: document.getElementById("resumeDropZone"),
    clearResumeFileBtn: document.getElementById("clearResumeFileBtn"),
    lobbyCvHint: document.getElementById("lobbyCvHint"),
    lobbyAutoMediaToggle: document.getElementById("lobbyAutoMediaToggle"),
    lobbyAutoGreetToggle: document.getElementById("lobbyAutoGreetToggle"),
    lobbyAutoAvatarToggle: document.getElementById("lobbyAutoAvatarToggle"),
    openTechCheckBtn: document.getElementById("openTechCheckBtn"),
    techCheckModal: document.getElementById("techCheckModal"),
    closeTechCheckBtn: document.getElementById("closeTechCheckBtn"),
    techCheckVideo: document.getElementById("techCheckVideo"),
    techCheckCameraSelect: document.getElementById("techCheckCameraSelect"),
    techCheckMicSelect: document.getElementById("techCheckMicSelect"),
    techCheckCameraStatus: document.getElementById("techCheckCameraStatus"),
    techCheckMicStatus: document.getElementById("techCheckMicStatus"),
    techCheckMicLevel: document.getElementById("techCheckMicLevel"),
    techCheckSpeakerBtn: document.getElementById("techCheckSpeakerBtn"),
    techCheckSpeakerStatus: document.getElementById("techCheckSpeakerStatus"),
    techCheckPingStatus: document.getElementById("techCheckPingStatus"),
    roomQuickChipsRow: document.getElementById("roomQuickChipsRow"),
    endInterviewBtn: document.getElementById("endInterviewBtn"),
    roomDrawer: document.getElementById("roomDrawer"),
    roomDrawerTitle: document.getElementById("roomDrawerTitle"),
    closeRoomDrawerBtn: document.getElementById("closeRoomDrawerBtn"),
    drawerPickCvBtn: document.getElementById("drawerPickCvBtn"),
  };

  // ============================================================================
  // 1. TELEMETRİ LOG, TOAST BİLDİRİMİ & DİYALOG EKRANI YARDIMCILARI
  // ============================================================================

  function showToast(message, type = "info", durationMs = 4200) {
    if (!dom.toastContainer) return;
    const styles = {
      success: "bg-emerald-950/95 border-emerald-500/50 text-emerald-100",
      warning: "bg-amber-950/95 border-amber-500/50 text-amber-100",
      error: "bg-rose-950/95 border-rose-500/50 text-rose-100",
      info: "bg-slate-900/95 border-cyan-500/45 text-slate-100",
    };
    const icons = {
      success: "✓",
      warning: "⚠",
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

  let telemetryEventCounter = 0;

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
    telemetryEventCounter += 1;
    if (dom.telemetryCountBadge) {
      dom.telemetryCountBadge.textContent = String(Math.min(telemetryEventCounter, 999));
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
          candidate_name: candidateName,
          role_title: roleTitle,
          interview_preset: presetId,
          interviewer_persona: personaId,
          job_description: jdText || null,
          candidate_profile: {
            source: "studio_web_ui",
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
      showToast(`Oturum başlatılamadı: ${err.message}`, "error");
    } finally {
      dom.startSessionBtn.disabled = false;
      dom.startSessionBtn.innerHTML = `<span>🚀 Mülakata Başla</span>`;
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
        syncVoiceConfigToServer();
        startInterviewTimer(false);
        fetchAdaptiveProgress();
        showToast("Mülakat oturumu bağlandı — konuşabilir veya mesaj gönderebilirsiniz.", "success", 3200);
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
  // 3. SUNUCUDAN GELEN WEBSOCKET OLAYLARINI İŞLEME (TURN-ID KORUMALI)
  // ============================================================================

  function isActiveTurnMessage(msg) {
    if (!msg || !msg.turn_id) return true;
    if (!state.sync.turnId) return true;
    return msg.turn_id === state.sync.turnId;
  }

  function handleServerWebSocketMessage(msg) {
    const type = msg.type || "unknown";

    switch (type) {
      case "session_connected": {
        state.currentStage = msg.current_stage || "introduction";
        dom.currentStageBadge.textContent = state.currentStage;
        dom.interviewerStateSubtext.textContent = "Bağlantı kuruldu. İlk mesajınızı gönderin veya konuşun.";
        logTelemetry("IN", "session_connected", `stage=${state.currentStage}`);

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

        startNewSyncTurn(msg);
        if (msg.adaptive_metrics) {
          renderAdaptiveProgress(msg.adaptive_metrics);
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
        dom.interviewerStateSubtext.textContent = "⚡ Aday araya girdi — Ses, avatar ve altyazı anında durduruldu!";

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
          dom.sttLiveBadge.textContent = `🎙️ STT: ${provider}`;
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
  // 4. MASTER AUDIO CLOCK A/V/T SENKRONİZASYON MOTORU (SES + YAZI + AVATAR)
  // ============================================================================

  const TURKISH_OPEN_VOWELS = new Set(["a", "e", "o", "ö", "A", "E", "O", "Ö"]);
  const TURKISH_ROUND_VOWELS = new Set(["ı", "i", "u", "ü", "I", "İ", "U", "Ü"]);

  function ensurePlaybackAudioContext() {
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    if (!AudioCtx || !dom.interviewerAudioEl) return null;

    if (!state.playbackAudioCtx) {
      try {
        const ctx = new AudioCtx();
        const source = ctx.createMediaElementSource(dom.interviewerAudioEl);
        const analyser = ctx.createAnalyser();
        analyser.fftSize = 256;
        analyser.smoothingTimeConstant = 0.45;
        source.connect(analyser);
        analyser.connect(ctx.destination);

        state.playbackAudioCtx = ctx;
        state.playbackMediaSourceNode = source;
        state.playbackAnalyser = analyser;
        state.playbackFreqData = new Uint8Array(analyser.frequencyBinCount);
      } catch (err) {
        logTelemetry("WARN", "AUDIO_CTX_INIT", err.message);
      }
    }

    if (state.playbackAudioCtx && state.playbackAudioCtx.state === "suspended") {
      state.playbackAudioCtx.resume().catch(() => {});
    }
    return state.playbackAudioCtx;
  }

  function buildWordCharStarts(fullText, words) {
    const starts = [];
    let cursor = 0;
    for (let i = 0; i < words.length; i++) {
      const idx = fullText.indexOf(words[i], cursor);
      if (idx >= 0) {
        starts.push(idx);
        cursor = idx + words[i].length;
      } else {
        starts.push(cursor);
      }
    }
    return starts;
  }

  function computeFallbackWordWeights(words) {
    if (!words || words.length === 0) return [];
    const rawWeights = words.map((word) => {
      let vowels = 0;
      let alnum = 0;
      for (let i = 0; i < word.length; i++) {
        const ch = word[i];
        if (TURKISH_OPEN_VOWELS.has(ch) || TURKISH_ROUND_VOWELS.has(ch)) vowels += 1;
        if (/[0-9a-zA-ZçğıöşüÇĞİÖŞÜ]/.test(ch)) alnum += 1;
      }
      const base = Math.max(1.0, vowels * 1.15 + alnum * 0.22);
      const trimmed = word.replace(/["'”’)\]]+$/, "");
      let pause = 0;
      if (/[.!?]$/.test(trimmed)) pause = 2.1;
      else if (/[,;:]$/.test(trimmed)) pause = 1.15;
      return base + pause;
    });

    const total = rawWeights.reduce((a, b) => a + b, 0) || 1;
    const estTotalMs = Math.max(900, Math.round(total * 125));
    let acc = 0;
    return words.map((word, idx) => {
      const startRatio = acc / total;
      acc += rawWeights[idx];
      const endRatio = idx === words.length - 1 ? 1.0 : Math.min(1.0, acc / total);
      return {
        index: idx,
        word,
        weight: rawWeights[idx] / total,
        start_ratio: startRatio,
        end_ratio: endRatio,
        estimated_start_ms: Math.round(startRatio * estTotalMs),
        estimated_end_ms: Math.round(endRatio * estTotalMs),
      };
    });
  }

  function formatSecondsLabel(ms) {
    const sec = Math.max(0, (ms || 0) / 1000);
    return `${sec.toFixed(1)}s`;
  }

  function updateSyncModeBadge(sourceLabel, tone = "cyan") {
    if (!dom.syncModeBadge) return;
    dom.syncModeBadge.textContent = sourceLabel;
    const colorMap = {
      cyan: "text-[10px] px-1.5 py-0.5 rounded bg-cyan-950/70 border border-cyan-500/40 text-cyan-300 font-mono",
      indigo: "text-[10px] px-1.5 py-0.5 rounded bg-indigo-950/70 border border-indigo-500/40 text-indigo-300 font-mono",
      emerald: "text-[10px] px-1.5 py-0.5 rounded bg-emerald-950/70 border border-emerald-500/40 text-emerald-300 font-mono",
      amber: "text-[10px] px-1.5 py-0.5 rounded bg-amber-950/70 border border-amber-500/40 text-amber-300 font-mono",
    };
    dom.syncModeBadge.className = colorMap[tone] || colorMap.cyan;
  }

  function createLiveInterviewerDialogueCard(stage) {
    const card = document.createElement("div");
    card.className = "p-3 rounded-xl bg-slate-950/90 border border-indigo-500/40 text-slate-200 transition-colors";
    card.innerHTML = `
      <div class="flex items-center justify-between gap-2 mb-1">
        <span data-role="title" class="font-bold text-xs text-cyan-300">🤖 AI Mülakatçı</span>
        <span data-role="badge" class="text-[10px] px-2 py-0.5 rounded bg-slate-900 border border-slate-700 text-cyan-300 font-mono">${escapeHtml(stage)}</span>
      </div>
      <p data-role="text" class="text-xs leading-relaxed whitespace-pre-wrap text-slate-400 italic">⏳ Ses senkronizasyonu hazırlanıyor...</p>
    `;
    dom.dialogueStreamContainer.appendChild(card);
    dom.dialogueStreamContainer.scrollTop = dom.dialogueStreamContainer.scrollHeight;

    state.sync.dialogueCardEl = card;
    state.sync.dialogueCardTitleEl = card.querySelector('[data-role="title"]');
    state.sync.dialogueCardBadgeEl = card.querySelector('[data-role="badge"]');
    state.sync.dialogueCardTextEl = card.querySelector('[data-role="text"]');
    state.sync.interruptionCardRecorded = false;
  }

  function freezeDialogueCardAsInterrupted(partialText) {
    const sync = state.sync;
    const cleanPartial = (partialText || "").trim() || "(Henüz ilk kelime tamamlanmadan kesildi)";
    sync.interruptionCardRecorded = true;

    if (sync.dialogueCardEl && sync.dialogueCardTextEl) {
      sync.dialogueCardEl.className =
        "p-3 rounded-xl bg-amber-950/35 border border-amber-500/45 text-amber-100";
      if (sync.dialogueCardTitleEl) {
        sync.dialogueCardTitleEl.className = "font-bold text-xs text-amber-300";
        sync.dialogueCardTitleEl.textContent = "⚡ AI Mülakatçı (Söz Kesildi)";
      }
      if (sync.dialogueCardBadgeEl) {
        sync.dialogueCardBadgeEl.textContent = "INTERRUPTED";
      }
      sync.dialogueCardTextEl.className = "text-xs leading-relaxed whitespace-pre-wrap text-amber-100";
      sync.dialogueCardTextEl.textContent = `${cleanPartial}… ⚡ [söz kesildi]`;
      dom.dialogueStreamContainer.scrollTop = dom.dialogueStreamContainer.scrollHeight;
    } else {
      appendDialogueMessage({
        role: "interviewer",
        title: "⚡ Söz Kesildi (Barge-In / VAD)",
        text: `⚡ Söz Kesildi: "${cleanPartial}..."`,
        badge: "INTERRUPTED",
        isInterrupted: true,
      });
    }
  }

  function teardownAudioResources() {
    const sync = state.sync;

    if (sync.rafId) {
      cancelAnimationFrame(sync.rafId);
      sync.rafId = null;
    }

    if (sync.liveavatarStartFallbackTimer) {
      clearTimeout(sync.liveavatarStartFallbackTimer);
      sync.liveavatarStartFallbackTimer = null;
    }

    if (dom.interviewerAudioEl) {
      const audioEl = dom.interviewerAudioEl;
      audioEl.onplaying = null;
      audioEl.onended = null;
      audioEl.onerror = null;
      try {
        audioEl.pause();
        audioEl.removeAttribute("src");
        audioEl.load();
      } catch (_) {}
    }

    if (sync.mediaSource) {
      try {
        if (sync.mediaSource.readyState === "open") {
          sync.mediaSource.endOfStream();
        }
      } catch (_) {}
      sync.mediaSource = null;
      sync.sourceBuffer = null;
    }

    if (sync.mediaSourceUrl) {
      try {
        URL.revokeObjectURL(sync.mediaSourceUrl);
      } catch (_) {}
      sync.mediaSourceUrl = null;
    }

    if ("speechSynthesis" in window) {
      try {
        window.speechSynthesis.cancel();
      } catch (_) {}
    }

    sync.utterance = null;
    sync.mseQueue = [];
    sync.allAudioChunks = [];
    sync.mseFailed = false;
    sync.mseStartedPlayback = false;
  }

  function startNewSyncTurn(msg) {
    teardownAudioResources();
    ensurePlaybackAudioContext();

    const sync = state.sync;
    const fullText = (msg.text || "").trim();
    const words = Array.isArray(msg.words) && msg.words.length > 0 ? msg.words : fullText.split(/\s+/).filter(Boolean);
    const wordWeights =
      Array.isArray(msg.word_weights) && msg.word_weights.length === words.length
        ? msg.word_weights
        : computeFallbackWordWeights(words);

    sync.turnId = msg.turn_id || `turn-${Date.now()}`;
    sync.stage = msg.stage || state.currentStage;
    sync.phase = "buffering";
    sync.syncSource = "buffering";
    sync.isMockStream = false;
    sync.heygenHasLiveStream = Boolean(state.liveavatar.connected);
    sync.routedToLiveAvatar = false;
    sync.liveavatarClientPcmBridge = false;
    sync.serverStreamComplete = false;

    sync.fullText = fullText;
    sync.words = words;
    sync.wordWeights = wordWeights;
    sync.wordTimings = [];
    sync.wordCharStarts = buildWordCharStarts(fullText, words);
    sync.totalDurationMs = wordWeights.length > 0 ? wordWeights[wordWeights.length - 1].estimated_end_ms : 0;

    sync.currentPlaybackMs = 0;
    sync.playbackStartWallMs = 0;
    sync.lastRenderedWordIdx = -1;
    sync.spokenText = "";
    sync.lastHeartbeatWallMs = 0;

    sync.browserTtsBoundaryIdx = -1;
    sync.browserTtsEstDurationMs = sync.totalDurationMs || Math.max(1200, words.length * 380);
    sync.browserTtsStarted = false;
    sync.browserTtsBoundarySeen = false;
    sync.smoothedMouth = 0;

    state.currentInterviewerFullText = fullText;
    state.currentSpokenProgress = "";
    state.ttsChunkCount = 0;

    dom.ttsChunkCounter.textContent = "0 chunk";
    dom.syncProgressBar.style.width = "0%";
    dom.syncWordCounter.textContent = `0/${words.length} kelime`;
    dom.syncClockLabel.textContent = `0.0s / ${formatSecondsLabel(sync.totalDurationMs)}`;
    updateSyncModeBadge("⏳ Ses Senkronize Ediliyor...", "indigo");

    dom.interruptedAlertBanner.classList.add("hidden");
    dom.interruptedAlertBanner.classList.remove("flex");
    dom.interviewerStageCard.classList.remove("interrupted-glow");
    dom.liveSpokenSubtitle.innerHTML = `<span class="text-slate-400 italic">⏳ Ses hazırlanıyor — ses, avatar ve altyazı aynı anda başlayacaktır...</span>`;

    createLiveInterviewerDialogueCard(sync.stage);
    setInterviewerSpeakingState(true, "buffering");
  }

  function mergeWordTimings(incomingTimings) {
    if (!Array.isArray(incomingTimings) || incomingTimings.length === 0) return;
    const sync = state.sync;
    const byIndex = new Map();
    for (let i = 0; i < sync.wordTimings.length; i++) {
      byIndex.set(sync.wordTimings[i].index, sync.wordTimings[i]);
    }
    for (let i = 0; i < incomingTimings.length; i++) {
      const item = incomingTimings[i];
      if (item && typeof item.index === "number") {
        byIndex.set(item.index, item);
      }
    }
    sync.wordTimings = Array.from(byIndex.values()).sort((a, b) => a.index - b.index);
    if (sync.wordTimings.length > 0) {
      const lastEnd = sync.wordTimings[sync.wordTimings.length - 1].end_ms || 0;
      if (lastEnd > sync.totalDurationMs) {
        sync.totalDurationMs = lastEnd;
      }
    }
  }

  function decodeBase64ToUint8Array(base64Data) {
    if (!base64Data) return null;
    try {
      const binaryStr = atob(base64Data);
      if (
        binaryStr.startsWith("AUDIO_PCM:") ||
        binaryStr.startsWith("ID3_SIMULATED_MP3_CHUNK_")
      ) {
        return { isMock: true, bytes: null };
      }
      const bytes = new Uint8Array(binaryStr.length);
      for (let i = 0; i < binaryStr.length; i++) {
        bytes[i] = binaryStr.charCodeAt(i);
      }
      return { isMock: false, bytes };
    } catch (_) {
      return null;
    }
  }

  function initMseStreamForTurn(turnId) {
    const sync = state.sync;
    if (sync.mediaSource || sync.mseFailed) return;
    if (!("MediaSource" in window) || !MediaSource.isTypeSupported("audio/mpeg")) {
      sync.mseFailed = true;
      return;
    }

    try {
      const ms = new MediaSource();
      const url = URL.createObjectURL(ms);
      sync.mediaSource = ms;
      sync.mediaSourceUrl = url;

      ms.addEventListener("sourceopen", () => {
        if (state.sync.turnId !== turnId || state.sync.mediaSource !== ms) return;
        try {
          const sb = ms.addSourceBuffer("audio/mpeg");
          sb.mode = "sequence";
          sync.sourceBuffer = sb;

          sb.addEventListener("updateend", () => {
            if (state.sync.turnId !== turnId) return;
            if (!sync.mseStartedPlayback && dom.interviewerAudioEl.buffered.length > 0) {
              sync.mseStartedPlayback = true;
              beginAudioElementPlayback(turnId);
            }
            flushMseQueue(turnId);
          });

          sb.addEventListener("error", () => {
            sync.mseFailed = true;
            logTelemetry("WARN", "MSE_BUFFER_ERROR", "Blob senkron yedeğine geçiliyor");
          });

          flushMseQueue(turnId);
        } catch (err) {
          sync.mseFailed = true;
          logTelemetry("WARN", "MSE_OPEN_FALLBACK", err.message);
        }
      });

      dom.interviewerAudioEl.src = url;
    } catch (err) {
      sync.mseFailed = true;
      logTelemetry("WARN", "MSE_INIT_FALLBACK", err.message);
    }
  }

  function flushMseQueue(turnId) {
    const sync = state.sync;
    if (sync.turnId !== turnId || sync.mseFailed) return;
    const sb = sync.sourceBuffer;
    const ms = sync.mediaSource;
    if (!sb || !ms || ms.readyState !== "open" || sb.updating) return;

    if (sync.mseQueue.length > 0) {
      const nextChunk = sync.mseQueue.shift();
      try {
        sb.appendBuffer(nextChunk);
      } catch (err) {
        sync.mseFailed = true;
        logTelemetry("WARN", "MSE_APPEND_ERROR", err.message);
      }
      return;
    }

    if (sync.serverStreamComplete && ms.readyState === "open") {
      try {
        ms.endOfStream();
      } catch (_) {}
    }
  }

  function handleIncomingTtsChunk(msg) {
    const sync = state.sync;
    state.ttsChunkCount += 1;
    dom.ttsChunkCounter.textContent = `${state.ttsChunkCount} chunk`;

    if (msg.word_timings && msg.word_timings.length > 0) {
      mergeWordTimings(msg.word_timings);
    }

    // 1. LiveAvatar LITE doğrudan PCM 24kHz akışı: ses LiveKit avatarından gelecek, yerel MP3 çalma!
    if (msg.routed_to_liveavatar && state.liveavatar.connected) {
      sync.isMockStream = false;
      sync.routedToLiveAvatar = true;
      sync.heygenHasLiveStream = true;
      sync.syncSource = "liveavatar_pcm_sync";
      scheduleLiveAvatarOnsetFallback(sync.turnId);
      if (state.ttsChunkCount === 1 || state.ttsChunkCount % 5 === 0) {
        logTelemetry(
          "IN",
          "tts_audio_chunk",
          `turn=${sync.turnId} chunk=#${state.ttsChunkCount} src=liveavatar_pcm_sync timings=${sync.wordTimings.length}`
        );
      }
      return;
    }

    const decoded = decodeBase64ToUint8Array(msg.audio_base64);
    const isMockChunk = Boolean(msg.is_mock || (decoded && decoded.isMock));

    if (isMockChunk) {
      sync.isMockStream = true;
      sync.syncSource = "browser_tts";
      // Mock modda metni 60ms/kelime hızında erkenden akıtmıyoruz;
      // tarayıcı sesi başladığında sesle birebir eşzamanlı akacak!
      return;
    }

    // 2. LiveAvatar bağlı ama ElevenLabs planı MP3 döndürdüyse: MP3 parçalarını biriktir,
    //    yerel <audio> çalma — Web Audio 24kHz PCM'e çevirip LiveAvatar'a göndereceğiz!
    if (msg.liveavatar_client_pcm_bridge && state.liveavatar.connected && decoded && decoded.bytes && decoded.bytes.length > 0) {
      sync.isMockStream = false;
      sync.liveavatarClientPcmBridge = true;
      sync.heygenHasLiveStream = true;
      sync.syncSource = "liveavatar_pcm_sync";
      sync.allAudioChunks.push(decoded.bytes);
      return;
    }

    if (decoded && decoded.bytes && decoded.bytes.length > 0) {
      sync.isMockStream = false;
      sync.syncSource = msg.sync_source || (sync.wordTimings.length > 0 ? "elevenlabs_alignment" : "elevenlabs_stream");
      sync.allAudioChunks.push(decoded.bytes);

      if (!sync.mseFailed) {
        if (!sync.mediaSource) {
          initMseStreamForTurn(sync.turnId);
        }
        sync.mseQueue.push(decoded.bytes);
        flushMseQueue(sync.turnId);
      }
    }

    if (state.ttsChunkCount === 1 || state.ttsChunkCount % 5 === 0) {
      logTelemetry(
        "IN",
        "tts_audio_chunk",
        `turn=${sync.turnId} chunk=#${state.ttsChunkCount} src=${sync.syncSource} timings=${sync.wordTimings.length}`
      );
    }
  }

  function appendStreamingSentence(msg) {
    const sync = state.sync;
    const nextFullText = (msg.text || "").trim();
    if (!nextFullText) return;

    const nextWords =
      Array.isArray(msg.words) && msg.words.length > 0
        ? msg.words
        : nextFullText.split(/\s+/).filter(Boolean);
    const nextWeights =
      Array.isArray(msg.word_weights) && msg.word_weights.length === nextWords.length
        ? msg.word_weights
        : computeFallbackWordWeights(nextWords);

    sync.fullText = nextFullText;
    sync.words = nextWords;
    sync.wordWeights = nextWeights;
    sync.wordCharStarts = buildWordCharStarts(nextFullText, nextWords);
    state.currentInterviewerFullText = nextFullText;

    if (nextWeights.length > 0) {
      const estEnd = nextWeights[nextWeights.length - 1].estimated_end_ms || 0;
      if (estEnd > sync.totalDurationMs) {
        sync.totalDurationMs = estEnd;
      }
      if (sync.isMockStream && estEnd > sync.browserTtsEstDurationMs) {
        sync.browserTtsEstDurationMs = estEnd;
      }
    }
  }

  function handleTurnStreamComplete(msg) {
    const sync = state.sync;
    sync.serverStreamComplete = true;

    if (msg.text && msg.text.trim()) {
      appendStreamingSentence(msg);
    }
    if (msg.word_timings && msg.word_timings.length > 0) {
      mergeWordTimings(msg.word_timings);
    }
    if (typeof msg.total_duration_ms === "number" && msg.total_duration_ms > 0) {
      sync.totalDurationMs = msg.total_duration_ms;
    }
    if (msg.sync_source && !sync.isMockStream) {
      sync.syncSource = msg.sync_source;
    }

    const ttfbStr = typeof msg.ttfb_ms === "number" && msg.ttfb_ms > 0 ? ` TTFB=${msg.ttfb_ms}ms` : "";
    const sentStr = typeof msg.sentences_count === "number" ? ` sentences=${msg.sentences_count}` : "";
    logTelemetry(
      "IN",
      "interviewer_turn_complete",
      `turn=${sync.turnId} src=${sync.syncSource}${sentStr}${ttfbStr} timings=${sync.wordTimings.length} chunks=${sync.allAudioChunks.length}`
    );

    // 0. LiveAvatar LITE canlı video/ses akışı aktifse:
    if (state.liveavatar.connected && (sync.routedToLiveAvatar || msg.routed_to_liveavatar)) {
      sync.routedToLiveAvatar = true;
      sync.syncSource = "liveavatar_pcm_sync";
      scheduleLiveAvatarOnsetFallback(sync.turnId);
      refreshSessionStateCounters();
      return;
    }

    if (
      state.liveavatar.connected &&
      (sync.liveavatarClientPcmBridge || msg.liveavatar_client_pcm_bridge) &&
      sync.allAudioChunks.length > 0
    ) {
      sync.liveavatarClientPcmBridge = true;
      sync.syncSource = "liveavatar_pcm_sync";
      bridgeMp3ChunksToLiveAvatarPcm(sync.turnId, sync.allAudioChunks);
      refreshSessionStateCounters();
      return;
    }

    // 1. Gerçek ElevenLabs MP3 akışı varsa
    if (sync.allAudioChunks.length > 0 && !sync.isMockStream) {
      if (!sync.mseFailed && sync.mediaSource) {
        flushMseQueue(sync.turnId);
        if (!sync.mseStartedPlayback) {
          sync.mseStartedPlayback = true;
          beginAudioElementPlayback(sync.turnId);
        }
      } else {
        playAccumulatedBlobAudio(sync.turnId);
      }
      refreshSessionStateCounters();
      return;
    }

    // 2. Mock TTS modundaysa tarayıcı SpeechSynthesis ile birebir senkron başlat
    if (sync.fullText) {
      startSynchronizedBrowserTts(sync.turnId);
    } else {
      finishTurnPlaybackSynchronously(sync.turnId, "empty_response");
    }
    refreshSessionStateCounters();
  }

  function beginAudioElementPlayback(turnId) {
    const sync = state.sync;
    if (sync.turnId !== turnId || !dom.interviewerAudioEl) return;

    ensurePlaybackAudioContext();
    const audioEl = dom.interviewerAudioEl;

    audioEl.onplaying = () => {
      if (state.sync.turnId !== turnId) return;
      if (state.sync.phase !== "playing") {
        state.sync.phase = "playing";
        state.sync.playbackStartWallMs = performance.now();
        setInterviewerSpeakingState(true, "playing");
        const label =
          state.sync.wordTimings.length > 0
            ? "ElevenLabs Alignment Lock"
            : "Master Audio Clock";
        updateSyncModeBadge(label, "emerald");
        sendPlaybackStateToServer(turnId, "playing", 0, "");
        startMasterSyncRafLoop(turnId);
      }
    };

    audioEl.onended = () => {
      if (state.sync.turnId !== turnId) return;
      finishTurnPlaybackSynchronously(turnId, "audio_ended");
    };

    audioEl.onerror = () => {
      if (state.sync.turnId !== turnId) return;
      if (!sync.mseFailed && sync.allAudioChunks.length > 0 && sync.serverStreamComplete) {
        sync.mseFailed = true;
        playAccumulatedBlobAudio(turnId);
      } else {
        startSynchronizedBrowserTts(turnId);
      }
    };

    audioEl.play().catch((err) => {
      if (state.sync.turnId !== turnId) return;
      logTelemetry("WARN", "AUDIO_PLAY_FALLBACK", err.message || "Autoplay engellendi");
      startSynchronizedBrowserTts(turnId);
    });
  }

  function playAccumulatedBlobAudio(turnId) {
    const sync = state.sync;
    if (sync.turnId !== turnId || sync.allAudioChunks.length === 0) return;

    try {
      const blob = new Blob(sync.allAudioChunks, { type: "audio/mpeg" });
      if (sync.mediaSourceUrl) {
        try {
          URL.revokeObjectURL(sync.mediaSourceUrl);
        } catch (_) {}
      }
      sync.mediaSource = null;
      sync.sourceBuffer = null;
      sync.mediaSourceUrl = URL.createObjectURL(blob);
      dom.interviewerAudioEl.src = sync.mediaSourceUrl;
      beginAudioElementPlayback(turnId);
    } catch (err) {
      logTelemetry("WARN", "BLOB_AUDIO_ERROR", err.message);
      startSynchronizedBrowserTts(turnId);
    }
  }

  function startSynchronizedBrowserTts(turnId) {
    const sync = state.sync;
    if (sync.turnId !== turnId) return;

    sync.syncSource = "browser_tts";
    sync.isMockStream = true;
    updateSyncModeBadge("Browser TTS Word-Lock", "cyan");

    if (!sync.fullText || !("speechSynthesis" in window)) {
      // Headless / SpeechSynthesis olmayan tarayıcıda gerçekçi zaman-tabanlı senkron akış
      sync.phase = "playing";
      sync.playbackStartWallMs = performance.now();
      sync.browserTtsStarted = true;
      setInterviewerSpeakingState(true, "playing");
      sendPlaybackStateToServer(turnId, "playing", 0, "");
      startMasterSyncRafLoop(turnId);
      return;
    }

    try {
      window.speechSynthesis.cancel();
      const utterance = new SpeechSynthesisUtterance(sync.fullText);
      utterance.lang = "tr-TR";
      utterance.rate = 1.02;
      sync.utterance = utterance;

      utterance.onstart = () => {
        if (state.sync.turnId !== turnId) return;
        sync.phase = "playing";
        sync.browserTtsStarted = true;
        sync.playbackStartWallMs = performance.now();
        setInterviewerSpeakingState(true, "playing");
        sendPlaybackStateToServer(turnId, "playing", 0, "");
        startMasterSyncRafLoop(turnId);
      };

      utterance.onboundary = (event) => {
        if (state.sync.turnId !== turnId) return;
        if (typeof event.charIndex === "number") {
          const wordIdx = mapCharIndexToWordIndex(event.charIndex, sync.wordCharStarts);
          if (wordIdx >= 0) {
            sync.browserTtsBoundarySeen = true;
            sync.browserTtsBoundaryIdx = wordIdx;
            // Gerçek konuşma hızını canlı kalibre et
            const elapsed = performance.now() - sync.playbackStartWallMs;
            const wObj = sync.wordWeights[wordIdx];
            if (elapsed > 250 && wObj && wObj.start_ratio > 0.08) {
              const projected = elapsed / wObj.start_ratio;
              sync.browserTtsEstDurationMs = Math.max(
                elapsed + 450,
                sync.browserTtsEstDurationMs * 0.45 + projected * 0.55
              );
            }
          }
        }
      };

      utterance.onend = () => {
        if (state.sync.turnId !== turnId) return;
        finishTurnPlaybackSynchronously(turnId, "browser_tts_ended");
      };

      utterance.onerror = () => {
        if (state.sync.turnId !== turnId) return;
        finishTurnPlaybackSynchronously(turnId, "browser_tts_error");
      };

      window.speechSynthesis.speak(utterance);

      // Bazı tarayıcılarda onstart gecikirse 350ms sonra güvenli başlatma kontrolü
      setTimeout(() => {
        if (state.sync.turnId === turnId && !sync.browserTtsStarted && sync.phase === "buffering") {
          sync.phase = "playing";
          sync.browserTtsStarted = true;
          sync.playbackStartWallMs = performance.now();
          setInterviewerSpeakingState(true, "playing");
          sendPlaybackStateToServer(turnId, "playing", 0, "");
          startMasterSyncRafLoop(turnId);
        }
      }, 350);
    } catch (_) {
      finishTurnPlaybackSynchronously(turnId, "browser_tts_exception");
    }
  }

  function mapCharIndexToWordIndex(charIndex, wordCharStarts) {
    if (!wordCharStarts || wordCharStarts.length === 0) return -1;
    let found = 0;
    for (let i = 0; i < wordCharStarts.length; i++) {
      if (wordCharStarts[i] <= charIndex) {
        found = i;
      } else {
        break;
      }
    }
    return found;
  }

  function resolveActiveWordIndex(nowMs, effectiveDurationMs) {
    const sync = state.sync;
    const totalWords = sync.words.length;
    if (totalWords === 0) return -1;

    // 1. Öncelik: ElevenLabs milisaniye hassasiyetli kelime hizalaması
    if (!sync.isMockStream && sync.wordTimings.length > 0) {
      let scale = 1.0;
      const lastTimingEnd = sync.wordTimings[sync.wordTimings.length - 1].end_ms || 0;
      if (
        sync.serverStreamComplete &&
        effectiveDurationMs > 200 &&
        lastTimingEnd > 200
      ) {
        const ratioDiff = Math.abs(effectiveDurationMs - lastTimingEnd) / effectiveDurationMs;
        if (ratioDiff > 0.08 && ratioDiff < 0.45) {
          scale = effectiveDurationMs / lastTimingEnd;
        }
      }

      let activeIdx = 0;
      for (let i = 0; i < sync.wordTimings.length; i++) {
        const startMs = sync.wordTimings[i].start_ms * scale;
        if (nowMs >= startMs) {
          activeIdx = Math.min(totalWords - 1, sync.wordTimings[i].index);
        } else {
          break;
        }
      }
      return Math.min(totalWords - 1, activeIdx);
    }

    // 2. Öncelik: Tarayıcı SpeechSynthesis onboundary kilidi + kalibreli ağırlık eğrisi
    if (sync.isMockStream) {
      if (sync.browserTtsBoundarySeen && sync.browserTtsBoundaryIdx >= 0) {
        return Math.min(totalWords - 1, sync.browserTtsBoundaryIdx);
      }
      const dur = Math.max(effectiveDurationMs, nowMs + 250, 900);
      const progress = Math.min(0.985, nowMs / dur);
      let idx = 0;
      for (let i = 0; i < sync.wordWeights.length; i++) {
        if (progress >= sync.wordWeights[i].start_ratio) idx = i;
        else break;
      }
      return Math.min(totalWords - 1, idx);
    }

    // 3. Öncelik: Ham MP3 akışı + ağırlıklı süre eğrisi
    const dur = Math.max(effectiveDurationMs, nowMs + 250, 900);
    const progress = Math.min(0.99, nowMs / dur);
    let idx = 0;
    for (let i = 0; i < sync.wordWeights.length; i++) {
      if (progress >= sync.wordWeights[i].start_ratio) idx = i;
      else break;
    }
    return Math.min(totalWords - 1, idx);
  }

  function renderSynchronizedSubtitle(activeWordIdx, isFinalCompleted = false) {
    const sync = state.sync;
    const words = sync.words;
    if (!words || words.length === 0) return;

    if (isFinalCompleted) {
      sync.spokenText = sync.fullText;
      state.currentSpokenProgress = sync.fullText;
      dom.liveSpokenSubtitle.innerHTML = `<span class="subtitle-word-spoken">${escapeHtml(sync.fullText)}</span>`;
      if (sync.dialogueCardTextEl) {
        sync.dialogueCardTextEl.className = "text-xs leading-relaxed whitespace-pre-wrap text-slate-200";
        sync.dialogueCardTextEl.textContent = sync.fullText;
        dom.dialogueStreamContainer.scrollTop = dom.dialogueStreamContainer.scrollHeight;
      }
      return;
    }

    if (activeWordIdx < 0 || activeWordIdx === sync.lastRenderedWordIdx) return;
    sync.lastRenderedWordIdx = activeWordIdx;

    const clampedIdx = Math.min(words.length - 1, activeWordIdx);
    const spokenSoFar = words.slice(0, clampedIdx + 1).join(" ");
    sync.spokenText = spokenSoFar;
    state.currentSpokenProgress = spokenSoFar;

    const beforeActive = clampedIdx > 0 ? words.slice(0, clampedIdx).join(" ") + " " : "";
    const activeWord = words[clampedIdx] || "";

    dom.liveSpokenSubtitle.innerHTML =
      `<span class="subtitle-word subtitle-word-spoken">${escapeHtml(beforeActive)}</span>` +
      `<span class="subtitle-word subtitle-word-active">${escapeHtml(activeWord)}</span>`;

    if (sync.dialogueCardTextEl) {
      sync.dialogueCardTextEl.className = "text-xs leading-relaxed whitespace-pre-wrap text-slate-200";
      sync.dialogueCardTextEl.textContent = spokenSoFar;
      dom.dialogueStreamContainer.scrollTop = dom.dialogueStreamContainer.scrollHeight;
    }
  }

  function computePhonemeOpennessForWord(word, nowMs) {
    if (!word) return 0.08;
    const idx = Math.floor((nowMs / 85) % word.length);
    const ch = word[idx] || "";
    const cadence = 0.72 + 0.28 * Math.sin(nowMs * 0.022);
    if (TURKISH_OPEN_VOWELS.has(ch)) return Math.min(1.0, 0.88 * cadence);
    if (TURKISH_ROUND_VOWELS.has(ch)) return Math.min(0.75, 0.56 * cadence);
    if (/[.,!?;:]/.test(ch)) return 0.05;
    return 0.28 * cadence;
  }

  function renderAvatarAndSpectrumFrame(nowMs, activeWordIdx) {
    const sync = state.sync;
    const bars = dom.interviewerVisualizer.querySelectorAll(".wave-bar");
    let speechEnergy = 0;

    // Gerçek Web Audio AnalyserNode FFT verisi (LiveAvatar LiveKit uzak sesi veya ElevenLabs MP3)
    const activeAnalyser =
      state.liveavatar.connected && state.liveavatar.analyser && state.liveavatar.freqData
        ? state.liveavatar.analyser
        : !sync.isMockStream &&
          state.playbackAnalyser &&
          state.playbackFreqData &&
          dom.interviewerAudioEl &&
          !dom.interviewerAudioEl.paused
        ? state.playbackAnalyser
        : null;
    const activeFreqData =
      activeAnalyser === state.liveavatar.analyser
        ? state.liveavatar.freqData
        : state.playbackFreqData;

    if (activeAnalyser && activeFreqData) {
      activeAnalyser.getByteFrequencyData(activeFreqData);
      const data = activeFreqData;

      // İnsan sesi temel bantları (~250Hz - 3800Hz -> bin 2..28)
      let energySum = 0;
      const startBin = 2;
      const endBin = Math.min(data.length, 28);
      for (let i = startBin; i < endBin; i++) {
        energySum += data[i];
      }
      speechEnergy = Math.min(1.0, (energySum / Math.max(1, endBin - startBin)) / 135);

      bars.forEach((bar, idx) => {
        const binIdx = Math.min(data.length - 1, 2 + Math.floor(idx * 1.6));
        const val = data[binIdx] / 255;
        const px = Math.max(5, Math.round(5 + val * 30));
        bar.style.height = `${px}px`;
      });
    } else {
      // Browser TTS / Fonem tabanlı doğal dudak + spektrum zarfı
      const currentWord = sync.words[Math.max(0, activeWordIdx)] || "";
      speechEnergy = computePhonemeOpennessForWord(currentWord, nowMs);
      bars.forEach((bar, idx) => {
        const centerWeight = 1 - Math.abs(idx - 7.5) / 9;
        const harmonic = 0.55 + 0.45 * Math.sin(nowMs * 0.018 + idx * 0.72);
        const px = Math.max(5, Math.round(5 + speechEnergy * centerWeight * harmonic * 28));
        bar.style.height = `${px}px`;
      });
    }

    // Yumuşatılmış dudak açıklığı (fast attack, smooth release)
    const alpha = speechEnergy > sync.smoothedMouth ? 0.48 : 0.26;
    sync.smoothedMouth = sync.smoothedMouth + (speechEnergy - sync.smoothedMouth) * alpha;
    const mouth = sync.smoothedMouth;

    if (dom.avatarMouthOpen) {
      const ry = (1.2 + mouth * 6.8).toFixed(2);
      const rx = (6.8 + mouth * 2.4).toFixed(2);
      dom.avatarMouthOpen.setAttribute("ry", ry);
      dom.avatarMouthOpen.setAttribute("rx", rx);
    }
    if (dom.avatarMouthLipHighlight) {
      const curveY = (64 + mouth * 3.8).toFixed(1);
      dom.avatarMouthLipHighlight.setAttribute("d", `M53 64 Q60 ${curveY} 67 64`);
    }
    if (dom.avatarHeadGroup) {
      const swayY = (Math.sin(nowMs * 0.0045) * mouth * 1.4).toFixed(2);
      dom.avatarHeadGroup.setAttribute("transform", `translate(0, ${swayY})`);
    }
    if (dom.avatarPulseRing) {
      const scale = (1 + mouth * 0.14).toFixed(3);
      dom.avatarPulseRing.style.transform = `scale(${scale})`;
      dom.avatarPulseRing.style.borderColor = `rgba(34, 211, 238, ${(0.25 + mouth * 0.65).toFixed(2)})`;
    }
    if (dom.avatarGlowRing) {
      dom.avatarGlowRing.style.opacity = (mouth * 0.85).toFixed(2);
    }

    // Doğal göz kırpma
    const wall = performance.now();
    if (sync.nextBlinkWallMs === 0) {
      sync.nextBlinkWallMs = wall + 2600 + Math.random() * 2400;
    }
    const isBlinking = wall >= sync.nextBlinkWallMs && wall <= sync.blinkUntilWallMs;
    if (wall >= sync.nextBlinkWallMs && sync.blinkUntilWallMs < sync.nextBlinkWallMs) {
      sync.blinkUntilWallMs = wall + 130;
    } else if (wall > sync.blinkUntilWallMs && sync.blinkUntilWallMs >= sync.nextBlinkWallMs) {
      sync.nextBlinkWallMs = wall + 3000 + Math.random() * 2800;
    }
    const eyeRy = isBlinking ? "0.6" : "3.6";
    if (dom.avatarLeftEye) dom.avatarLeftEye.setAttribute("ry", eyeRy);
    if (dom.avatarRightEye) dom.avatarRightEye.setAttribute("ry", eyeRy);
  }

  function resetAvatarToIdle() {
    state.sync.smoothedMouth = 0;
    if (dom.avatarMouthOpen) {
      dom.avatarMouthOpen.setAttribute("ry", "1.2");
      dom.avatarMouthOpen.setAttribute("rx", "7");
    }
    if (dom.avatarMouthLipHighlight) {
      dom.avatarMouthLipHighlight.setAttribute("d", "M53 64 Q60 65.5 67 64");
    }
    if (dom.avatarHeadGroup) {
      dom.avatarHeadGroup.setAttribute("transform", "translate(0, 0)");
    }
    if (dom.avatarPulseRing) {
      dom.avatarPulseRing.style.transform = "scale(1)";
      dom.avatarPulseRing.style.borderColor = "rgba(129, 140, 248, 0.25)";
    }
    if (dom.avatarGlowRing) {
      dom.avatarGlowRing.style.opacity = "0";
    }
    if (dom.avatarLeftEye) dom.avatarLeftEye.setAttribute("ry", "3.6");
    if (dom.avatarRightEye) dom.avatarRightEye.setAttribute("ry", "3.6");
  }

  function sendPlaybackStateToServer(turnId, status, playbackMs, spokenText) {
    if (!state.isConnected || !turnId) return;
    sendWsJson({
      type: "playback_state",
      turn_id: turnId,
      status,
      playback_ms: Math.max(0, Math.round(playbackMs || 0)),
      spoken_text: spokenText || "",
    });
  }

  function startMasterSyncRafLoop(turnId) {
    const sync = state.sync;
    if (sync.rafId) {
      cancelAnimationFrame(sync.rafId);
      sync.rafId = null;
    }

    if (sync.liveavatarStartFallbackTimer) {
      clearTimeout(sync.liveavatarStartFallbackTimer);
      sync.liveavatarStartFallbackTimer = null;
    }

    function tick() {
      if (state.sync.turnId !== turnId || state.sync.phase !== "playing") {
        state.sync.rafId = null;
        return;
      }

      let nowMs = 0;
      let effectiveDurationMs = sync.totalDurationMs || 1000;
      const isLiveAvatarDriven = Boolean(
        state.liveavatar.connected && (sync.routedToLiveAvatar || sync.liveavatarClientPcmBridge)
      );

      if (isLiveAvatarDriven) {
        nowMs = Math.max(0, performance.now() - sync.playbackStartWallMs);
        effectiveDurationMs = Math.max(sync.totalDurationMs || 1200, nowMs + 120);
        // LiveAvatar speak_ended olayı gelmezse toplam süre + 1.2s emniyet kilidi
        if (sync.serverStreamComplete && sync.totalDurationMs > 300 && nowMs >= sync.totalDurationMs + 1200) {
          finishTurnPlaybackSynchronously(turnId, "liveavatar_duration_lock");
          return;
        }
      } else if (!sync.isMockStream && dom.interviewerAudioEl) {
        const audioEl = dom.interviewerAudioEl;
        nowMs = (audioEl.currentTime || 0) * 1000;

        if (sync.serverStreamComplete && Number.isFinite(audioEl.duration) && audioEl.duration > 0.2) {
          effectiveDurationMs = audioEl.duration * 1000;
        } else {
          let bufferedMs = 0;
          if (audioEl.buffered && audioEl.buffered.length > 0) {
            bufferedMs = audioEl.buffered.end(audioEl.buffered.length - 1) * 1000;
          }
          effectiveDurationMs = Math.max(sync.totalDurationMs || 1200, bufferedMs * 1.12, nowMs + 400);
        }
      } else {
        nowMs = Math.max(0, performance.now() - sync.playbackStartWallMs);
        effectiveDurationMs = Math.max(sync.browserTtsEstDurationMs || 1500, nowMs + 250);

        // SpeechSynthesis desteği olmayan headless ortamda otomatik bitiş kilidi
        if (!("speechSynthesis" in window) && nowMs >= sync.browserTtsEstDurationMs) {
          finishTurnPlaybackSynchronously(turnId, "paced_clock_ended");
          return;
        }
        // Chrome'da nadir görülen SpeechSynthesis onend atlama koruması
        if (
          "speechSynthesis" in window &&
          sync.browserTtsStarted &&
          nowMs > 1200 &&
          !window.speechSynthesis.speaking &&
          !window.speechSynthesis.pending
        ) {
          finishTurnPlaybackSynchronously(turnId, "browser_tts_idle_lock");
          return;
        }
      }

      sync.currentPlaybackMs = Math.round(nowMs);
      const activeWordIdx = resolveActiveWordIndex(nowMs, effectiveDurationMs);

      // 1. Yazı (Altyazı + Canlı Diyalog Kartı) — Ses saatiyle aynı karede
      renderSynchronizedSubtitle(activeWordIdx, false);

      // 2. Görüntü (Avatar Dudak Senkronu + Gerçek FFT Spektrum) — Ses saatiyle aynı karede
      renderAvatarAndSpectrumFrame(nowMs, activeWordIdx);

      // 3. Canlı A/V/T Telemetri Şeridi
      const pct = Math.min(99, Math.max(0, (nowMs / Math.max(1, effectiveDurationMs)) * 100));
      dom.syncProgressBar.style.width = `${pct.toFixed(1)}%`;
      dom.syncClockLabel.textContent = `${formatSecondsLabel(nowMs)} / ${formatSecondsLabel(effectiveDurationMs)}`;
      dom.syncWordCounter.textContent = `${Math.min(sync.words.length, activeWordIdx + 1)}/${sync.words.length} kelime`;

      // 4. Sunucuya 350ms aralıkla Master Clock konumu bildir (doğru barge-in kesme noktası için)
      const wallNow = performance.now();
      if (wallNow - sync.lastHeartbeatWallMs >= 350) {
        sync.lastHeartbeatWallMs = wallNow;
        sendPlaybackStateToServer(turnId, "progress", nowMs, sync.spokenText);
      }

      sync.rafId = requestAnimationFrame(tick);
    }

    sync.rafId = requestAnimationFrame(tick);
  }

  function finishTurnPlaybackSynchronously(turnId, finishReason = "audio_ended") {
    const sync = state.sync;
    if (sync.turnId !== turnId || sync.phase === "completed" || sync.phase === "interrupted") {
      return;
    }

    if (sync.rafId) {
      cancelAnimationFrame(sync.rafId);
      sync.rafId = null;
    }

    if (sync.liveavatarStartFallbackTimer) {
      clearTimeout(sync.liveavatarStartFallbackTimer);
      sync.liveavatarStartFallbackTimer = null;
    }

    const audioEl = dom.interviewerAudioEl;
    const finalMs =
      !sync.isMockStream && audioEl && Number.isFinite(audioEl.duration) && audioEl.duration > 0
        ? Math.round(audioEl.duration * 1000)
        : Math.max(sync.currentPlaybackMs, Math.round(performance.now() - (sync.playbackStartWallMs || performance.now())));

    sync.phase = "completed";
    sync.currentPlaybackMs = finalMs;

    // Yazı, Ses ve Avatar aynı milisaniyede tam %100 olarak kapanır
    renderSynchronizedSubtitle(sync.words.length - 1, true);
    resetAvatarToIdle();
    setInterviewerSpeakingState(false);

    dom.syncProgressBar.style.width = "100%";
    dom.syncClockLabel.textContent = `${formatSecondsLabel(finalMs)} / ${formatSecondsLabel(finalMs)}`;
    dom.syncWordCounter.textContent = `${sync.words.length}/${sync.words.length} kelime`;
    updateSyncModeBadge("✓ A/V/T Senkron (0ms drift)", "emerald");

    if (sync.dialogueCardEl) {
      sync.dialogueCardEl.className = "p-3 rounded-xl bg-slate-950/90 border border-slate-800 text-slate-200";
    }

    sendPlaybackStateToServer(turnId, "ended", finalMs, sync.fullText);
    logTelemetry(
      "SYNC",
      "AVT_COMPLETE",
      `turn=${turnId} reason=${finishReason} duration=${formatSecondsLabel(finalMs)} words=${sync.words.length} drift=0ms`
    );
  }

  function captureAndStopInterviewerPlayback(reason = "barge_in") {
    const sync = state.sync;
    const wasSpeaking = Boolean(
      state.isInterviewerSpeaking || sync.phase === "playing" || sync.phase === "buffering"
    );
    const snapshot = {
      turnId: sync.turnId,
      spokenText: (sync.spokenText || state.currentSpokenProgress || "").trim(),
      playbackMs: sync.currentPlaybackMs || 0,
      wasSpeaking,
    };

    if (sync.phase === "playing" || sync.phase === "buffering") {
      sync.phase = "interrupted";
    }

    teardownAudioResources();
    resetAvatarToIdle();
    setInterviewerSpeakingState(false);

    if (wasSpeaking && state.liveavatar.connected && state.isConnected) {
      sendWsJson({ type: "liveavatar_interrupt", turn_id: snapshot.turnId });
    }

    if (wasSpeaking) {
      updateSyncModeBadge(`⚡ Kesildi @ ${formatSecondsLabel(snapshot.playbackMs)}`, "amber");
      sendPlaybackStateToServer(snapshot.turnId, "interrupted", snapshot.playbackMs, snapshot.spokenText);
    }

    return snapshot;
  }

  function setInterviewerSpeakingState(isSpeaking, mode = "playing") {
    state.isInterviewerSpeaking = isSpeaking;

    if (isSpeaking) {
      dom.interviewerStageCard.classList.add("speaking-glow");
      dom.interviewerLiveDot.className =
        "absolute -bottom-0.5 -right-0.5 w-3 h-3 rounded-full bg-indigo-400 animate-ping border-2 border-slate-950";
      dom.interviewerStateSubtext.textContent =
        mode === "buffering"
          ? "⏳ Ses ve zaman damgaları senkronize ediliyor..."
          : "🔊 Mülakatçı konuşuyor — Ses, avatar ve altyazı eşzamanlı (Söz kesilebilir)...";
    } else {
      dom.interviewerStageCard.classList.remove("speaking-glow");
      dom.interviewerLiveDot.className =
        "absolute -bottom-0.5 -right-0.5 w-3 h-3 rounded-full bg-emerald-400 border-2 border-slate-950";
      if (!dom.interviewerStageCard.classList.contains("interrupted-glow")) {
        dom.interviewerStateSubtext.textContent = "Dinlemede — Yanıtınızı konuşarak veya yazarak iletebilirsiniz.";
      }
      resetVisualizerBars();
      resetAvatarToIdle();
    }
  }

  function resetVisualizerBars() {
    const bars = dom.interviewerVisualizer.querySelectorAll(".wave-bar");
    bars.forEach((bar, idx) => {
      bar.style.height = `${(idx % 3) * 4 + 6}px`;
    });
  }

  function stopAllInterviewerAudioImmediately() {
    return captureAndStopInterviewerPlayback("immediate_stop");
  }

  // ============================================================================
  // 5. PDF ÖZGEÇMİŞ (CV) YÜKLEME & PGVECTOR RAG ENTEGRASYONU
  // ============================================================================

  async function uploadResumePdf() {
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
        title: "📄 Özgeçmiş (CV) pgvector RAG Veritabanına Kaydedildi",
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
      dom.uploadResumeBtn.innerHTML = `<span>📥 Yükle / Güncelle</span>`;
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
        video: { width: { ideal: 1280 }, height: { ideal: 720 }, ...(techCheckCameraId ? { deviceId: { ideal: techCheckCameraId } } : { facingMode: "user" }) },
        audio: {
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
          ...(techCheckMicId ? { deviceId: { ideal: techCheckMicId } } : {}),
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
      showToast(`Kamera/Mikrofon erişimi sağlanamadı: ${err.message}`, "error");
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
    const freqArray = new Uint8Array(analyser.frequencyBinCount);
    const binHz = audioCtx.sampleRate / analyser.fftSize;
    const speechMinBin = Math.max(1, Math.floor(300 / binHz));
    const speechMaxBin = Math.min(freqArray.length - 1, Math.ceil(3400 / binHz));

    function updateVadBadge(text, tone) {
      if (!dom.vadStateBadge) return;
      dom.vadStateBadge.textContent = text;
      const styles = {
        idle: "text-[10px] px-1.5 py-0.5 rounded bg-slate-900/90 border border-slate-700 text-slate-400 font-mono",
        noise: "text-[10px] px-1.5 py-0.5 rounded bg-amber-950/80 border border-amber-500/40 text-amber-300 font-mono",
        speech: "text-[10px] px-1.5 py-0.5 rounded bg-emerald-950/80 border border-emerald-500/40 text-emerald-300 font-mono font-semibold",
      };
      dom.vadStateBadge.className = styles[tone] || styles.idle;
    }

    function measureRmsLoop() {
      if (!state.analyserNode) return;
      state.analyserNode.getFloatTimeDomainData(dataArray);
      state.analyserNode.getByteFrequencyData(freqArray);

      let sumSquares = 0;
      for (let i = 0; i < dataArray.length; i++) {
        sumSquares += dataArray[i] * dataArray[i];
      }
      const rms = Math.sqrt(sumSquares / dataArray.length);
      state.currentRms = rms;

      // İnsan konuşma frekans bandı (300Hz - 3400Hz) enerji oranı
      let speechBandSum = 0;
      let totalBandSum = 0;
      for (let i = 1; i < freqArray.length; i++) {
        const v = freqArray[i];
        totalBandSum += v;
        if (i >= speechMinBin && i <= speechMaxBin) {
          speechBandSum += v;
        }
      }
      const speechRatio = totalBandSum > 10 ? speechBandSum / totalBandSum : 0;
      state.vadSpeechBandRatio = speechRatio;

      // Bar yüzdesi (0.25 RMS -> %100 tam ölçek)
      const pct = Math.min(100, Math.round((rms / 0.25) * 100));
      dom.micLevelBar.style.width = `${pct}%`;
      dom.micLevelText.textContent = `${rms.toFixed(3)} RMS`;

      const now = performance.now();
      const aboveThreshold = rms > state.vadThreshold && state.isMicEnabled;
      const isSpeechLike = aboveThreshold && speechRatio >= 0.42;

      // Hysteresis: Sürdürülebilir konuşma onayı (~8 kare ≈ 135ms), klavye/darbe seslerini eler
      if (isSpeechLike) {
        state.vadSpeechFrames = Math.min(20, state.vadSpeechFrames + 1);
        state.lastSpeechWallMs = now;
      } else {
        state.vadSpeechFrames = Math.max(0, state.vadSpeechFrames - 2);
      }

      const confirmedSpeech = state.vadSpeechFrames >= 8;
      state.vadConfirmedSpeaking = confirmedSpeech;

      if (confirmedSpeech) {
        dom.candidateStageCard.classList.add("candidate-speaking-glow");
        updateVadBadge("🗣️ Konuşma Onaylandı", "speech");
      } else if (aboveThreshold && !isSpeechLike) {
        dom.candidateStageCard.classList.remove("candidate-speaking-glow");
        updateVadBadge("🔇 Gürültü Filtrelendi", "noise");
      } else {
        dom.candidateStageCard.classList.remove("candidate-speaking-glow");
        updateVadBadge("Sessiz", "idle");
      }

      // OTOMATİK AKILLI VAD SÖZ KESME (BARGE-IN) KONTROLÜ:
      // Konuşma bandı + 135ms sürdürülebilir konuşma onayı + 220ms hoparlör başlangıç koruması
      const pastStartupGrace =
        state.sync.phase === "playing" &&
        state.sync.playbackStartWallMs > 0 &&
        now - state.sync.playbackStartWallMs > 220;
      if (
        dom.autoVadToggle.checked &&
        state.isMicEnabled &&
        state.isInterviewerSpeaking &&
        pastStartupGrace &&
        confirmedSpeech &&
        now - state.lastVadTriggerTime > state.vadCooldownMs
      ) {
        state.lastVadTriggerTime = now;
        state.vadSpeechFrames = 0;
        triggerImmediateVadBargeIn("auto_smart_vad", rms);
      }

      // Tarayıcı SpeechRecognition yoksa (Firefox/Safari), konuşma bitiminde (950ms sessizlik)
      // tamponlanan tam sesi doğrudan Sunucu STT'ye gönder
      if (
        !state.isSttActive &&
        dom.hybridServerSttToggle &&
        dom.hybridServerSttToggle.checked &&
        state.utteranceAudioBlobs.length >= 2 &&
        state.lastSpeechWallMs > 0 &&
        now - state.lastSpeechWallMs > 950 &&
        !confirmedSpeech
      ) {
        state.lastSpeechWallMs = 0;
        flushUtteranceAudioToServerStt("");
      }

      state.vadAnimationFrame = requestAnimationFrame(measureRmsLoop);
    }

    state.vadAnimationFrame = requestAnimationFrame(measureRmsLoop);
  }

  function triggerImmediateVadBargeIn(sourceReason = "manual_vad", rmsValue = 0) {
    // 1. İstemci tarafındaki ses, avatar ve altyazıyı milisaniyesinde dondur ve tam duyulan metni al
    const snapshot = captureAndStopInterviewerPlayback(sourceReason);
    if (snapshot.wasSpeaking && !state.sync.interruptionCardRecorded) {
      freezeDialogueCardAsInterrupted(snapshot.spokenText);
    }

    // 2. Sunucuya vad_speech_start sinyalini gerçek Master Audio Clock konumuyla gönder
    if (state.isConnected) {
      sendWsJson({
        type: "vad_speech_start",
        turn_id: snapshot.turnId,
        reason: sourceReason,
        rms_energy: Number(rmsValue.toFixed(4)),
        client_spoken_text: snapshot.spokenText,
        playback_ms: snapshot.playbackMs,
      });
      logTelemetry(
        "OUT",
        "vad_speech_start",
        `reason=${sourceReason} rms=${rmsValue.toFixed(3)} playback=${snapshot.playbackMs}ms`
      );
    }
  }

  function startAudioChunkStreamer(stream) {
    if (typeof MediaRecorder === "undefined") return;
    const audioTracks = stream.getAudioTracks();
    if (audioTracks.length === 0) return;

    const audioOnlyStream = new MediaStream([audioTracks[0]]);
    const preferredTypes = ["audio/webm;codecs=opus", "audio/webm", "audio/ogg;codecs=opus"];
    const selectedMime =
      preferredTypes.find((t) => MediaRecorder.isTypeSupported && MediaRecorder.isTypeSupported(t)) || "";

    let recorder;
    try {
      recorder = selectedMime
        ? new MediaRecorder(audioOnlyStream, { mimeType: selectedMime })
        : new MediaRecorder(audioOnlyStream);
      state.recorderMimeType = selectedMime || recorder.mimeType || "audio/webm";
    } catch (_) {
      return;
    }

    state.mediaRecorder = recorder;
    state.utteranceAudioBlobs = [];

    recorder.ondataavailable = (event) => {
      if (!event.data || event.data.size === 0 || !state.isConnected || !state.isMicEnabled) return;

      // Hibrit Sunucu STT için anlamlı konuşma parçalarını tam ses tamponunda biriktir (maks ~16sn)
      if (state.currentRms > 0.012 || state.vadConfirmedSpeaking || state.latestInterimTranscript) {
        state.utteranceAudioBlobs.push(event.data);
        if (state.utteranceAudioBlobs.length > 40) {
          state.utteranceAudioBlobs.shift();
        }
      }
    };

    try {
      recorder.start(400);
    } catch (_) {}
  }

  function blobToBase64Payload(blob) {
    return new Promise((resolve) => {
      if (!blob || blob.size === 0) {
        resolve("");
        return;
      }
      const reader = new FileReader();
      reader.onloadend = () => {
        const res = (reader.result || "").toString();
        resolve(res.split(",")[1] || "");
      };
      reader.onerror = () => resolve("");
      reader.readAsDataURL(blob);
    });
  }

  async function flushUtteranceAudioToServerStt(browserTranscript = "") {
    if (!state.isConnected) return;
    const blobs = state.utteranceAudioBlobs.splice(0, state.utteranceAudioBlobs.length);
    if (blobs.length === 0 && !browserTranscript) return;

    const audioBlob = blobs.length > 0 ? new Blob(blobs, { type: state.recorderMimeType }) : null;
    const fullAudioB64 = audioBlob ? await blobToBase64Payload(audioBlob) : "";

    let snapshot = null;
    if (state.isInterviewerSpeaking || state.sync.phase === "playing" || state.sync.phase === "buffering") {
      snapshot = captureAndStopInterviewerPlayback("hybrid_stt_barge_in");
      if (snapshot.wasSpeaking && !state.sync.interruptionCardRecorded) {
        freezeDialogueCardAsInterrupted(snapshot.spokenText);
      }
    }

    if (browserTranscript) {
      appendDialogueMessage({
        role: "candidate",
        title: `🧑 ${dom.candidateNameInput.value || "Aday"} (Hibrit STT)`,
        text: browserTranscript,
        badge: snapshot && snapshot.wasSpeaking ? "⚡ Hibrit Barge-In" : "Hibrit Ses",
      });
    }

    sendWsJson({
      type: "audio_chunk",
      transcript: browserTranscript,
      fallback_transcript: browserTranscript,
      audio_base64: fullAudioB64,
      mime_type: state.recorderMimeType,
      use_server_stt: Boolean(dom.hybridServerSttToggle && dom.hybridServerSttToggle.checked && fullAudioB64),
      is_final: true,
      rms_energy: Number(state.currentRms.toFixed(4)),
      turn_id: snapshot ? snapshot.turnId : state.sync.turnId,
      client_spoken_text: snapshot ? snapshot.spokenText : "",
      playback_ms: snapshot ? snapshot.playbackMs : 0,
    });
    logTelemetry(
      "OUT",
      "audio_chunk (hybrid_stt)",
      `bytes=${audioBlob ? audioBlob.size : 0} text="${(browserTranscript || "(sunucu STT bekleniyor)").slice(0, 55)}"`
    );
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
    ensurePlaybackAudioContext();

    // Hibrit Sunucu STT aktifse ve gerçek mikrofon ses kaydı biriktiyse tam ses kaydıyla gönder
    if (
      dom.hybridServerSttToggle &&
      dom.hybridServerSttToggle.checked &&
      state.utteranceAudioBlobs.length > 0
    ) {
      flushUtteranceAudioToServerStt(transcriptText);
      return;
    }

    let snapshot = null;
    if (state.isInterviewerSpeaking || state.sync.phase === "playing" || state.sync.phase === "buffering") {
      snapshot = captureAndStopInterviewerPlayback("stt_final_barge_in");
      if (snapshot.wasSpeaking && !state.sync.interruptionCardRecorded) {
        freezeDialogueCardAsInterrupted(snapshot.spokenText);
      }
    }

    appendDialogueMessage({
      role: "candidate",
      title: `🧑 ${dom.candidateNameInput.value || "Aday"} (Mikrofon STT)`,
      text: transcriptText,
      badge: snapshot && snapshot.wasSpeaking ? "⚡ Canlı Ses Barge-In" : "Canlı Ses",
    });

    if (state.isConnected) {
      sendWsJson({
        type: "audio_chunk",
        transcript: transcriptText,
        is_final: true,
        rms_energy: Number(state.currentRms.toFixed(4)),
        turn_id: snapshot ? snapshot.turnId : state.sync.turnId,
        client_spoken_text: snapshot ? snapshot.spokenText : "",
        playback_ms: snapshot ? snapshot.playbackMs : 0,
      });
      logTelemetry("OUT", "audio_chunk (final_stt)", `"${transcriptText}"`);
    }
  }

  // ============================================================================
  // 8. ADAY METİN GÖNDERİMİ VE MANUEL BARGE-IN KONTROLLERİ
  // ============================================================================

  async function sendCandidateText(asBargeIn = false) {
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
        title: `🧑 ${dom.candidateNameInput.value || "Aday"}`,
        text: text,
        badge: "⚡ Barge-In",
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
        title: `🧑 ${dom.candidateNameInput.value || "Aday"}`,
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

  // ============================================================================
  // 9. EVENT LISTENER BAĞLANTILARI
  // ============================================================================

  let techCheckOpen = false;
  let techCheckRequest = 0;
  let techCheckStream = null;
  let techCheckAudioContext = null;
  let techCheckFrame = null;
  let techCheckPingAbort = null;
  let techCheckSpeakerContext = null;
  let techCheckCameraId = "";
  let techCheckMicId = "";

  function stopTechCheckMedia() {
    if (techCheckFrame !== null) cancelAnimationFrame(techCheckFrame);
    techCheckFrame = null;
    if (techCheckAudioContext) techCheckAudioContext.close().catch(() => {});
    techCheckAudioContext = null;
    if (techCheckStream) techCheckStream.getTracks().forEach((track) => track.stop());
    techCheckStream = null;
    dom.techCheckVideo.srcObject = null;
    dom.techCheckMicLevel.style.width = "0%";
  }

  async function refreshTechCheckDevices() {
    if (!navigator.mediaDevices.enumerateDevices) return;
    const devices = await navigator.mediaDevices.enumerateDevices();
    for (const [kind, select, selectedId, label] of [
      ["videoinput", dom.techCheckCameraSelect, techCheckCameraId, "Kamera"],
      ["audioinput", dom.techCheckMicSelect, techCheckMicId, "Mikrofon"],
    ]) {
      const matches = devices.filter((device) => device.kind === kind);
      select.replaceChildren();
      if (!matches.length) select.add(new Option(`${label} bulunamadı`, ""));
      matches.forEach((device, index) => select.add(new Option(device.label || `${label} ${index + 1}`, device.deviceId)));
      if (selectedId && matches.some((device) => device.deviceId === selectedId)) select.value = selectedId;
      select.disabled = matches.length < 2;
    }
  }

  async function startTechCheckMedia() {
    const request = ++techCheckRequest;
    stopTechCheckMedia();
    dom.techCheckCameraStatus.textContent = "Kamera açılıyor...";
    dom.techCheckMicStatus.textContent = "Mikrofon açılıyor...";
    if (!navigator.mediaDevices?.getUserMedia) {
      dom.techCheckCameraStatus.textContent = "Tarayıcı cihaz erişimini desteklemiyor veya güvenli bağlantı gerekli.";
      dom.techCheckMicStatus.textContent = "Kullanılamıyor";
      return;
    }
    const video = { width: { ideal: 1280 }, height: { ideal: 720 }, ...(techCheckCameraId ? { deviceId: { exact: techCheckCameraId } } : {}) };
    const audio = { echoCancellation: true, noiseSuppression: true, autoGainControl: true, ...(techCheckMicId ? { deviceId: { exact: techCheckMicId } } : {}) };
    let stream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ video, audio });
    } catch (_) {
      const tracks = [];
      try {
        const camera = await navigator.mediaDevices.getUserMedia({ video, audio: false });
        tracks.push(...camera.getTracks());
      } catch (error) {
        dom.techCheckCameraStatus.textContent = `Kamera açılamadı: ${error.message}`;
      }
      try {
        const microphone = await navigator.mediaDevices.getUserMedia({ video: false, audio });
        tracks.push(...microphone.getTracks());
      } catch (error) {
        dom.techCheckMicStatus.textContent = `Mikrofon açılamadı: ${error.message}`;
      }
      stream = new MediaStream(tracks);
    }
    if (!techCheckOpen || request !== techCheckRequest) {
      stream.getTracks().forEach((track) => track.stop());
      return;
    }
    techCheckStream = stream;
    const cameraTrack = stream.getVideoTracks()[0];
    const micTrack = stream.getAudioTracks()[0];
    if (cameraTrack) {
      dom.techCheckVideo.srcObject = stream;
      dom.techCheckVideo.play().catch(() => {});
      dom.techCheckCameraStatus.textContent = "Kamera görüntüsü hazır";
      techCheckCameraId = cameraTrack.getSettings().deviceId || techCheckCameraId;
    }
    if (micTrack) {
      techCheckMicId = micTrack.getSettings().deviceId || techCheckMicId;
      const AudioContextClass = window.AudioContext || window.webkitAudioContext;
      if (AudioContextClass) {
        try {
          techCheckAudioContext = new AudioContextClass();
          const analyser = techCheckAudioContext.createAnalyser();
          analyser.fftSize = 1024;
          techCheckAudioContext.createMediaStreamSource(new MediaStream([micTrack])).connect(analyser);
          const samples = new Uint8Array(analyser.fftSize);
          const updateLevel = () => {
            if (!techCheckOpen || request !== techCheckRequest) return;
            analyser.getByteTimeDomainData(samples);
            let sum = 0;
            for (const sample of samples) sum += ((sample - 128) / 128) ** 2;
            const rms = Math.sqrt(sum / samples.length);
            dom.techCheckMicLevel.style.width = `${Math.min(100, Math.round(rms * 450))}%`;
            dom.techCheckMicStatus.textContent = rms > 0.015 ? "Ses algılanıyor" : "Konuşarak dene";
            techCheckFrame = requestAnimationFrame(updateLevel);
          };
          updateLevel();
        } catch (error) {
          dom.techCheckMicStatus.textContent = `Seviye ölçülemedi: ${error.message}`;
        }
      } else {
        dom.techCheckMicStatus.textContent = "Mikrofon açık; seviye ölçümü desteklenmiyor";
      }
    }
    try {
      await refreshTechCheckDevices();
    } catch (_) {
      // Bazı tarayıcılar cihaz listesini engeller; önizleme yine kullanılabilir.
    }
  }

  async function pingTechCheckServer() {
    techCheckPingAbort?.abort();
    const controller = new AbortController();
    techCheckPingAbort = controller;
    const timeout = setTimeout(() => controller.abort(), 5000);
    const started = performance.now();
    try {
      const response = await fetch(`${API_BASE}/health`, { cache: "no-store", signal: controller.signal });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      if (techCheckOpen && techCheckPingAbort === controller) {
        dom.techCheckPingStatus.textContent = `Bağlı · ${Math.round(performance.now() - started)} ms`;
        dom.techCheckPingStatus.className = "text-emerald-300";
      }
    } catch (error) {
      if (techCheckOpen && techCheckPingAbort === controller) {
        dom.techCheckPingStatus.textContent = `Bağlantı kurulamadı: ${error.name === "AbortError" ? "zaman aşımı" : error.message}`;
        dom.techCheckPingStatus.className = "text-rose-300";
      }
    } finally {
      clearTimeout(timeout);
      if (techCheckPingAbort === controller) techCheckPingAbort = null;
    }
  }

  function closeTechCheck() {
    techCheckOpen = false;
    techCheckRequest++;
    techCheckPingAbort?.abort();
    techCheckPingAbort = null;
    stopTechCheckMedia();
    if (techCheckSpeakerContext) techCheckSpeakerContext.close().catch(() => {});
    techCheckSpeakerContext = null;
    dom.techCheckSpeakerBtn.disabled = false;
    dom.techCheckModal.classList.add("hidden");
    dom.techCheckModal.classList.remove("flex");
    dom.openTechCheckBtn.focus();
  }

  dom.openTechCheckBtn.addEventListener("click", () => {
    techCheckOpen = true;
    dom.techCheckModal.classList.remove("hidden");
    dom.techCheckModal.classList.add("flex");
    dom.closeTechCheckBtn.focus();
    dom.techCheckPingStatus.textContent = "Ölçülüyor...";
    startTechCheckMedia();
    pingTechCheckServer();
  });
  dom.closeTechCheckBtn.addEventListener("click", closeTechCheck);
  dom.techCheckModal.addEventListener("click", (event) => {
    if (event.target === dom.techCheckModal) closeTechCheck();
  });
  dom.techCheckCameraSelect.addEventListener("change", () => {
    techCheckCameraId = dom.techCheckCameraSelect.value;
    startTechCheckMedia();
  });
  dom.techCheckMicSelect.addEventListener("change", () => {
    techCheckMicId = dom.techCheckMicSelect.value;
    startTechCheckMedia();
  });
  dom.techCheckSpeakerBtn.addEventListener("click", async () => {
    const AudioContextClass = window.AudioContext || window.webkitAudioContext;
    if (!AudioContextClass) {
      dom.techCheckSpeakerStatus.textContent = "Hoparlör testi bu tarayıcıda desteklenmiyor.";
      return;
    }
    dom.techCheckSpeakerBtn.disabled = true;
    try {
      const context = new AudioContextClass();
      techCheckSpeakerContext = context;
      await context.resume();
      const oscillator = context.createOscillator();
      const gain = context.createGain();
      oscillator.type = "sine";
      oscillator.frequency.value = 440;
      gain.gain.setValueAtTime(0.0001, context.currentTime);
      gain.gain.exponentialRampToValueAtTime(0.15, context.currentTime + 0.03);
      gain.gain.setValueAtTime(0.15, context.currentTime + 0.85);
      gain.gain.exponentialRampToValueAtTime(0.0001, context.currentTime + 1);
      oscillator.connect(gain).connect(context.destination);
      oscillator.start();
      oscillator.stop(context.currentTime + 1);
      dom.techCheckSpeakerStatus.textContent = "1 saniyelik test sesi çalıyor...";
      oscillator.onended = () => {
        context.close().catch(() => {});
        if (techCheckSpeakerContext === context) techCheckSpeakerContext = null;
        dom.techCheckSpeakerBtn.disabled = false;
        if (techCheckOpen) dom.techCheckSpeakerStatus.textContent = "Sesi duyduysan hoparlörün hazır.";
      };
    } catch (error) {
      dom.techCheckSpeakerBtn.disabled = false;
      dom.techCheckSpeakerStatus.textContent = `Ses çalınamadı: ${error.message}`;
    }
  });

  dom.startSessionBtn.addEventListener("click", () => {
    if (techCheckOpen) closeTechCheck();
    launchInterviewFromLobby();
  });

  function updateResumeSelectionUI() {
    const file = dom.resumeFileInput && dom.resumeFileInput.files && dom.resumeFileInput.files[0];
    if (file) {
      if (dom.resumeFileNameLabel) {
        dom.resumeFileNameLabel.textContent = `✅ ${file.name} (${(file.size / 1024).toFixed(1)} KB)`;
        dom.resumeFileNameLabel.className = "text-sm font-semibold text-emerald-300";
      }
      if (dom.lobbyCvHint) {
        dom.lobbyCvHint.textContent = "Hazır • Mülakata Başla dediğinde otomatik olarak yüklenecek";
        dom.lobbyCvHint.className = "text-xs text-emerald-400/90";
      }
      if (dom.clearResumeFileBtn) dom.clearResumeFileBtn.classList.remove("hidden");
    } else {
      if (dom.resumeFileNameLabel) {
        dom.resumeFileNameLabel.textContent = "PDF CV'ni buraya sürükle veya seçmek için tıkla";
        dom.resumeFileNameLabel.className = "text-sm font-medium text-slate-200";
      }
      if (dom.lobbyCvHint) {
        dom.lobbyCvHint.textContent = "PDF formatı (maks. 10 MB) • Mülakat başlarken otomatik analiz edilir";
        dom.lobbyCvHint.className = "text-xs text-slate-500";
      }
      if (dom.clearResumeFileBtn) dom.clearResumeFileBtn.classList.add("hidden");
    }
  }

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
      showToast("Söz kesme sinyalini test etmek için önce oturumu başlatın.", "warning");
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
    telemetryEventCounter = 0;
    if (dom.telemetryCountBadge) dom.telemetryCountBadge.textContent = "0";
  });

  // ============================================================================
  // 10. MÜLAKAT DEĞERLENDİRME & PUANLAMA RAPORU (SCORECARD MODAL)
  // ============================================================================

  let latestEvaluationReport = null;

  async function openEvaluationReportModal() {
    if (!state.sessionId) {
      showToast("Rapor üretmek için önce bir mülakat oturumu başlatın.", "warning");
      return;
    }

    dom.reportModal.classList.remove("hidden");
    dom.reportModal.classList.add("flex");
    dom.reportModalBody.innerHTML = `<p class="text-slate-400 italic py-6 text-center">⏳ 5 boyutlu mülakat değerlendirme raporu hesaplanıyor...</p>`;

    try {
      const res = await fetch(`${API_BASE}/api/v1/interviews/${state.sessionId}/report`, {
        method: "POST",
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const report = await res.json();
      latestEvaluationReport = report;
      renderEvaluationReport(report);
      logTelemetry(
        "REST",
        "EVALUATION_REPORT",
        `score=${report.overall_score}/100 rec=${report.hiring_recommendation}`
      );
    } catch (err) {
      dom.reportModalBody.innerHTML = `<p class="text-red-400">Rapor oluşturulamadı: ${escapeHtml(err.message)}</p>`;
      logTelemetry("ERR", "REPORT_ERROR", err.message);
    }
  }

  function renderEvaluationReport(report) {
    dom.reportModalSubtitle.textContent = `${report.candidate_name} • ${report.role_title} • ${report.turn_count} Tur`;

    const recColor =
      report.overall_score >= 85
        ? "bg-emerald-500/20 border-emerald-400/50 text-emerald-300"
        : report.overall_score >= 72
        ? "bg-cyan-500/20 border-cyan-400/50 text-cyan-300"
        : report.overall_score >= 58
        ? "bg-amber-500/20 border-amber-400/50 text-amber-300"
        : "bg-rose-500/20 border-rose-400/50 text-rose-300";

    const dimMeta = [
      ["technical_depth", "Teknik Derinlik"],
      ["system_design", "Sistem Tasarımı & Mimari"],
      ["communication_clarity", "İletişim Netliği"],
      ["resume_consistency", "CV–Yanıt Tutarlılığı (RAG)"],
      ["barge_in_composure", "Söz Kesme & Baskı Yönetimi"],
    ];

    const dims = report.dimensions || {};
    const dimBarsHtml = dimMeta
      .map(([key, label]) => {
        const d = dims[key] || { score: 0, rationale: "-" };
        const score = Math.max(0, Math.min(100, Number(d.score) || 0));
        return `
          <div class="p-3 rounded-xl bg-slate-950/80 border border-slate-800 space-y-1.5">
            <div class="flex items-center justify-between">
              <span class="font-semibold text-slate-200">${escapeHtml(label)}</span>
              <span class="font-mono font-bold text-cyan-300">${score}/100</span>
            </div>
            <div class="w-full h-2 rounded-full bg-slate-800 overflow-hidden">
              <div class="h-full bg-gradient-to-r from-indigo-500 to-cyan-400" style="width:${score}%"></div>
            </div>
            <p class="text-[11px] text-slate-400">${escapeHtml(d.rationale || "-")}</p>
          </div>
        `;
      })
      .join("");

    const strengthsHtml = (report.strengths || [])
      .map((s) => `<li class="text-emerald-200">✓ ${escapeHtml(s)}</li>`)
      .join("");
    const improvementsHtml = (report.improvement_areas || [])
      .map((s) => `<li class="text-amber-200">• ${escapeHtml(s)}</li>`)
      .join("");
    const quotesHtml = (report.evidence_quotes || [])
      .map(
        (q) =>
          `<blockquote class="border-l-2 border-indigo-500 pl-3 py-1 text-slate-300 italic bg-slate-950/60 rounded-r-lg">"${escapeHtml(q)}"</blockquote>`
      )
      .join("");

    const jdGap = report.jd_gap_analysis;
    const jdGapHtml =
      jdGap && jdGap.has_jd
        ? `
      <div class="p-3.5 rounded-xl bg-violet-950/30 border border-violet-500/30 space-y-1.5">
        <div class="flex items-center justify-between">
          <span class="font-bold text-violet-300">İş İlanı (JD) ↔ CV Boşluk Özeti</span>
          <span class="font-mono font-bold text-violet-200">%${Number(jdGap.match_score) || 0} (${escapeHtml(jdGap.match_level || "-")})</span>
        </div>
        <p class="text-xs text-slate-300">${escapeHtml(jdGap.summary || "")}</p>
        <div class="text-[11px] text-emerald-300"><strong>Örtüşen:</strong> ${escapeHtml((jdGap.matched_skills || []).join(", ") || "-")}</div>
        <div class="text-[11px] text-rose-300"><strong>Kritik Eksikler:</strong> ${escapeHtml((jdGap.missing_must_have_skills || []).join(", ") || "Yok")}</div>
      </div>
    `
        : "";

    const adaptiveSum = report.adaptive_summary;
    const adaptiveHtml =
      adaptiveSum && adaptiveSum.final_difficulty_level
        ? `
      <div class="p-3.5 rounded-xl bg-slate-950/80 border border-indigo-500/30 flex flex-wrap items-center justify-between gap-2 text-xs">
        <div>
          <span class="font-bold text-indigo-300">Adaptif Zorluk & Kapsam:</span>
          <span class="text-slate-200 ml-1">${escapeHtml(adaptiveSum.final_difficulty_label || adaptiveSum.final_difficulty_level)}</span>
          <span class="text-slate-400 ml-2">Ort. Derinlik: <strong class="text-cyan-300">${Number(adaptiveSum.avg_depth_score) || 0}/100</strong></span>
        </div>
        <span class="font-mono text-emerald-300">Konu Kapsamı: %${Number(adaptiveSum.coverage_percent) || 0}</span>
      </div>
    `
        : "";

    dom.reportModalBody.innerHTML = `
      <div class="flex flex-wrap items-center justify-between gap-4 p-4 rounded-xl bg-slate-950 border border-slate-800">
        <div>
          <div class="text-[11px] uppercase tracking-wider text-slate-400">Genel Değerlendirme Skoru</div>
          <div class="text-3xl font-extrabold text-white mt-0.5">${report.overall_score}<span class="text-base text-slate-500 font-normal"> / 100</span></div>
          ${
            report.interview_preset_name || report.interviewer_persona_name
              ? `<div class="text-[11px] text-slate-400 mt-1">${escapeHtml(report.interview_preset_name || "")} • ${escapeHtml(report.interviewer_persona_name || "")}</div>`
              : ""
          }
        </div>
        <div class="px-4 py-2 rounded-xl border font-bold text-sm ${recColor}">
          ${escapeHtml(report.hiring_recommendation || "-")}
        </div>
      </div>

      ${jdGapHtml}
      ${adaptiveHtml}

      <div class="p-3.5 rounded-xl bg-indigo-950/30 border border-indigo-500/30 text-slate-200 leading-relaxed">
        <div class="font-bold text-indigo-300 mb-1">Yönetici Özeti</div>
        <p>${escapeHtml(report.executive_summary || "")}</p>
      </div>

      <div class="grid grid-cols-1 md:grid-cols-2 gap-3">${dimBarsHtml}</div>

      <div class="grid grid-cols-1 md:grid-cols-2 gap-3">
        <div class="p-3.5 rounded-xl bg-emerald-950/25 border border-emerald-500/30 space-y-1.5">
          <div class="font-bold text-emerald-300">Güçlü Yönler</div>
          <ul class="space-y-1">${strengthsHtml}</ul>
        </div>
        <div class="p-3.5 rounded-xl bg-amber-950/25 border border-amber-500/30 space-y-1.5">
          <div class="font-bold text-amber-300">Gelişim Alanları</div>
          <ul class="space-y-1">${improvementsHtml}</ul>
        </div>
      </div>

      ${
        quotesHtml
          ? `<div class="space-y-2"><div class="font-bold text-slate-300">Diyalogdan Kanıt Alıntıları</div>${quotesHtml}</div>`
          : ""
      }
    `;
  }

  function closeEvaluationReportModal() {
    dom.reportModal.classList.add("hidden");
    dom.reportModal.classList.remove("flex");
  }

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

  // ============================================================================
  // 11. GEÇMİŞ MÜLAKAT OTURUMLARI LİSTESİ & OTURUMA DEVAM ETME (MİLESTONE 4)
  // ============================================================================

  async function refreshPastSessionsList() {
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
          <div class="text-[10px] text-slate-400 truncate mt-0.5">${escapeHtml(s.role_title)} • ${escapeHtml(s.current_stage)}</div>
        `;
        btn.addEventListener("click", () => restorePastSession(s.session_id));
        dom.pastSessionsList.appendChild(btn);
      });
    } catch (_) {}
  }

  async function restorePastSession(sessionId) {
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
      dom.currentStageBadge.textContent = state.currentStage;
      dom.turnCountBadge.textContent = String(state.turnCount);
      dom.interruptionCountBadge.textContent = String(state.interruptionCount);

      await connectWebSocket(state.sessionId);

      // Geçmiş diyalog mesajlarını ekrana geri yükle
      dom.dialogueStreamContainer.innerHTML = "";
      appendDialogueMessage({
        role: "system",
        title: "🕒 Oturum Geçmişi Geri Yüklendi",
        text: `${hist.candidate_name} (${hist.role_title}) oturumu ${hist.turn_count} tur ile geri yüklendi. Kaldığınız yerden devam edebilirsiniz.`,
        badge: state.currentStage,
      });

      (hist.messages || []).forEach((m) => {
        if (m.role === "candidate") {
          appendDialogueMessage({
            role: "candidate",
            title: `🧑 ${hist.candidate_name}`,
            text: m.content,
            badge: "Geçmiş",
          });
        } else if (m.role === "interviewer") {
          appendDialogueMessage({
            role: "interviewer",
            title: "🤖 AI Mülakatçı",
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

  if (dom.refreshSessionsBtn) {
    dom.refreshSessionsBtn.addEventListener("click", refreshPastSessionsList);
  }
  refreshPastSessionsList();

  // ============================================================================
  // 12. CANLI KODLAMA TAHTASI & HEYGEN LIVEAVATAR (LIVEKIT + LITE PCM 24KHZ)
  // ============================================================================

  function startLiveAvatarMasterSync(turnId, triggerSource = "agent.speak_started") {
    const sync = state.sync;
    if (!turnId || sync.turnId !== turnId) return;
    if (sync.phase === "playing" || sync.phase === "completed" || sync.phase === "interrupted") {
      return;
    }

    if (sync.liveavatarStartFallbackTimer) {
      clearTimeout(sync.liveavatarStartFallbackTimer);
      sync.liveavatarStartFallbackTimer = null;
    }

    sync.phase = "playing";
    sync.playbackStartWallMs = performance.now();
    setInterviewerSpeakingState(true, "playing");
    updateSyncModeBadge("LiveAvatar HD A/V Lock", "emerald");
    sendPlaybackStateToServer(turnId, "playing", 0, "");
    startMasterSyncRafLoop(turnId);
    logTelemetry("SYNC", "LIVEAVATAR_CLOCK_LOCK", `turn=${turnId} trigger=${triggerSource}`);
  }

  function scheduleLiveAvatarOnsetFallback(turnId) {
    const sync = state.sync;
    if (sync.turnId !== turnId || sync.phase === "playing" || sync.liveavatarStartFallbackTimer) {
      return;
    }
    // LiveAvatar speak_started olayı 900ms içinde ulaşmazsa altyazı saatini güvenle başlat
    sync.liveavatarStartFallbackTimer = setTimeout(() => {
      sync.liveavatarStartFallbackTimer = null;
      if (state.sync.turnId === turnId && state.sync.phase === "buffering") {
        startLiveAvatarMasterSync(turnId, "onset_fallback");
      }
    }, 900);
  }

  function handleLiveAvatarServerEvent(msg) {
    const evType = msg.event_type || "";
    const activeTurnId = state.sync.turnId;
    logTelemetry("LIVEAVATAR", evType || "event", `turn=${activeTurnId || "-"} state=${msg.state || "-"}`);

    if (evType === "agent.speak_started") {
      state.liveavatar.speakingActive = true;
      if (activeTurnId && state.sync.phase === "buffering") {
        startLiveAvatarMasterSync(activeTurnId, "agent.speak_started");
      }
    } else if (evType === "agent.speak_ended") {
      state.liveavatar.speakingActive = false;
      if (activeTurnId && state.sync.phase === "playing") {
        finishTurnPlaybackSynchronously(activeTurnId, "liveavatar_speak_ended");
      }
    } else if (evType === "agent.speak_interrupted") {
      state.liveavatar.speakingActive = false;
    }
  }

  function uint8ArrayToBase64(bytes) {
    let binary = "";
    const chunkSize = 0x8000;
    for (let i = 0; i < bytes.length; i += chunkSize) {
      binary += String.fromCharCode.apply(null, bytes.subarray(i, i + chunkSize));
    }
    return btoa(binary);
  }

  async function bridgeMp3ChunksToLiveAvatarPcm(turnId, mp3Chunks) {
    if (!state.liveavatar.connected || !state.isConnected || !mp3Chunks || mp3Chunks.length === 0) {
      playAccumulatedBlobAudio(turnId);
      return;
    }

    try {
      const mp3Blob = new Blob(mp3Chunks, { type: "audio/mpeg" });
      const arrayBuf = await mp3Blob.arrayBuffer();
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      const decodeCtx = state.playbackAudioCtx || new AudioCtx();
      const decodedAudio = await decodeCtx.decodeAudioData(arrayBuf.slice(0));

      // LiveAvatar LITE gereksinimi: 24,000 Hz, mono, 16-bit signed little-endian PCM
      const targetSampleRate = 24000;
      const targetLength = Math.max(1, Math.ceil(decodedAudio.duration * targetSampleRate));
      const offlineCtx = new OfflineAudioContext(1, targetLength, targetSampleRate);
      const srcNode = offlineCtx.createBufferSource();
      srcNode.buffer = decodedAudio;
      srcNode.connect(offlineCtx.destination);
      srcNode.start(0);
      const rendered = await offlineCtx.startRendering();

      if (state.sync.turnId !== turnId || state.sync.phase === "interrupted") {
        return;
      }

      const floatSamples = rendered.getChannelData(0);
      const pcmBytes = new Uint8Array(floatSamples.length * 2);
      const view = new DataView(pcmBytes.buffer);
      for (let i = 0; i < floatSamples.length; i++) {
        const s = Math.max(-1, Math.min(1, floatSamples[i]));
        view.setInt16(i * 2, s < 0 ? s * 0x8000 : s * 0x7fff, true);
      }

      // Gerçek ses süresini Master Clock ile eşitle
      const actualMs = Math.round(decodedAudio.duration * 1000);
      if (actualMs > 200) {
        state.sync.totalDurationMs = actualMs;
      }

      // 24,000 bayt (~0.5sn) kareler halinde sunucu -> LiveAvatar WS'ye aktar
      const frameBytes = 24000;
      for (let offset = 0; offset < pcmBytes.length; offset += frameBytes) {
        if (state.sync.turnId !== turnId || state.sync.phase === "interrupted") {
          return;
        }
        const slice = pcmBytes.subarray(offset, Math.min(pcmBytes.length, offset + frameBytes));
        const isLast = offset + frameBytes >= pcmBytes.length;
        sendWsJson({
          type: "liveavatar_pcm_push",
          turn_id: turnId,
          audio_base64: uint8ArrayToBase64(slice),
          is_final: isLast,
        });
      }

      scheduleLiveAvatarOnsetFallback(turnId);
      logTelemetry(
        "LIVEAVATAR",
        "PCM_BRIDGE_SENT",
        `turn=${turnId} duration=${actualMs}ms pcm=${pcmBytes.length}B`
      );
    } catch (err) {
      logTelemetry("WARN", "PCM_BRIDGE_FALLBACK", `${err.message} — yerel ses oynatılıyor`);
      state.sync.liveavatarClientPcmBridge = false;
      playAccumulatedBlobAudio(turnId);
    }
  }

  function showLiveAvatarVideoMode(isLiveVideo) {
    if (dom.liveavatarVideoStage) {
      dom.liveavatarVideoStage.classList.toggle("hidden", !isLiveVideo);
    }
    if (dom.svgAvatarContainer) {
      dom.svgAvatarContainer.classList.toggle("hidden", isLiveVideo);
    }
  }

  function setupLiveAvatarRemoteAudioAnalyser(mediaStreamTrack) {
    try {
      if (state.liveavatar.audioCtx) {
        state.liveavatar.audioCtx.close().catch(() => {});
        state.liveavatar.audioCtx = null;
      }
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      if (!AudioCtx || !mediaStreamTrack) return;

      const ctx = new AudioCtx();
      const stream = new MediaStream([mediaStreamTrack]);
      const source = ctx.createMediaStreamSource(stream);
      const analyser = ctx.createAnalyser();
      analyser.fftSize = 256;
      analyser.smoothingTimeConstant = 0.45;
      source.connect(analyser);

      state.liveavatar.audioCtx = ctx;
      state.liveavatar.analyser = analyser;
      state.liveavatar.freqData = new Uint8Array(analyser.frequencyBinCount);
      state.liveavatar.remoteStream = stream;
    } catch (err) {
      logTelemetry("WARN", "LIVEAVATAR_ANALYSER_WARN", err.message);
    }
  }

  function findPresetVoiceById(voiceId) {
    const clean = (voiceId || "").trim();
    return (state.voice.presets || []).find((v) => v.voice_id === clean) || null;
  }

  function getEffectiveSelectedAvatarMeta() {
    const rawId = dom.liveavatarSelect ? dom.liveavatarSelect.value.trim() : "";
    if (rawId && state.liveavatar.avatarsById[rawId]) {
      return state.liveavatar.avatarsById[rawId];
    }
    if (state.liveavatar.defaultAvatarId && state.liveavatar.avatarsById[state.liveavatar.defaultAvatarId]) {
      return state.liveavatar.avatarsById[state.liveavatar.defaultAvatarId];
    }
    if (state.liveavatar.avatarsList && state.liveavatar.avatarsList.length > 0) {
      return state.liveavatar.avatarsList[0];
    }
    return { avatar_id: rawId, name: "", gender: "unknown" };
  }

  function computeLocalResolvedVoice() {
    const av = getEffectiveSelectedAvatarMeta();
    if (state.voice.mode === "manual" && state.voice.selectedVoiceId) {
      const preset = findPresetVoiceById(state.voice.selectedVoiceId);
      return {
        voice_id: state.voice.selectedVoiceId,
        voice_name: preset ? preset.name : `Özel (${state.voice.selectedVoiceId.slice(0, 8)}…)`,
        voice_mode: "manual",
        gender: preset ? preset.gender : av.gender || "unknown",
        avatar_gender: av.gender || "unknown",
      };
    }

    let resolvedId = state.voice.defaultVoiceId;
    if (av.recommended_voice_id) {
      resolvedId = av.recommended_voice_id;
    } else if (av.gender === "female") {
      resolvedId = state.voice.defaultFemaleVoiceId;
    } else if (av.gender === "male") {
      resolvedId = state.voice.defaultMaleVoiceId;
    }
    const preset = findPresetVoiceById(resolvedId);
    return {
      voice_id: resolvedId,
      voice_name: av.recommended_voice_name || (preset ? preset.name : resolvedId.slice(0, 8)),
      voice_mode: "auto",
      gender: preset ? preset.gender : av.gender || "unknown",
      avatar_gender: av.gender || "unknown",
    };
  }

  function updateActiveVoiceBadge(resolvedInfo) {
    if (!dom.activeVoiceBadge) return;
    const info = resolvedInfo || computeLocalResolvedVoice();
    const gIcon = info.gender === "female" ? "👩" : info.gender === "male" ? "👨" : "🎙️";
    const modeTag = info.voice_mode === "manual" ? "Manuel" : "Oto";
    dom.activeVoiceBadge.textContent = `${gIcon} ${info.voice_name || "Ses"} (${modeTag})`;
    dom.activeVoiceBadge.title = `Aktif ElevenLabs Sesi: ${info.voice_name} | Mod: ${modeTag} | ID: ${info.voice_id || state.voice.resolvedVoiceId || "-"}`;
  }

  async function syncVoiceConfigToServer() {
    const av = getEffectiveSelectedAvatarMeta();
    const localResolved = computeLocalResolvedVoice();
    state.voice.resolvedVoiceId = localResolved.voice_id;
    state.voice.resolvedVoiceName = localResolved.voice_name;
    state.voice.resolvedGender = localResolved.gender;
    updateActiveVoiceBadge(localResolved);

    const payload = {
      voice_mode: state.voice.mode,
      voice_id: state.voice.mode === "manual" ? state.voice.selectedVoiceId : null,
      avatar_id: av.avatar_id || null,
      avatar_name: av.name || null,
      avatar_gender: av.gender && av.gender !== "unknown" ? av.gender : null,
    };

    if (state.isConnected) {
      sendWsJson({
        type: "set_voice_config",
        ...payload,
      });
      return;
    }

    if (state.sessionId) {
      try {
        const res = await fetch(`${API_BASE}/api/v1/interviews/${state.sessionId}/voice`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        });
        if (res.ok) {
          const data = await res.json();
          updateActiveVoiceBadge(data);
        }
      } catch (_) {}
    }
  }

  async function loadVoiceCatalog() {
    if (!dom.ttsVoiceSelect) return;
    try {
      const res = await fetch(`${API_BASE}/api/v1/interviews/tts/voices`);
      if (!res.ok) {
        updateActiveVoiceBadge();
        return;
      }
      const data = await res.json();
      if (data.default_voice_id) state.voice.defaultVoiceId = data.default_voice_id;
      if (data.default_female_voice_id) state.voice.defaultFemaleVoiceId = data.default_female_voice_id;
      if (data.default_male_voice_id) state.voice.defaultMaleVoiceId = data.default_male_voice_id;
      if (Array.isArray(data.voices) && data.voices.length > 0) {
        state.voice.presets = data.voices;
        const femaleVoices = data.voices.filter((v) => v.gender === "female");
        const maleVoices = data.voices.filter((v) => v.gender === "male");
        const prevVal = dom.ttsVoiceSelect.value || "auto";

        const buildOpts = (list, icon) =>
          list
            .map(
              (v) =>
                `<option value="${escapeHtml(v.voice_id)}">${icon} ${escapeHtml(v.name)} — ${escapeHtml(v.style || "")}</option>`
            )
            .join("");

        dom.ttsVoiceSelect.innerHTML =
          `<option value="auto">🎙️ Ses: Otomatik (Avatara Göre)</option>` +
          `<optgroup label="👩 Kadın Sesleri (TR)">${buildOpts(femaleVoices, "👩")}</optgroup>` +
          `<optgroup label="👨 Erkek Sesleri (TR)">${buildOpts(maleVoices, "👨")}</optgroup>` +
          `<optgroup label="⚙️ Özel"><option value="custom">✏️ Özel Voice ID Gir...</option></optgroup>`;
        dom.ttsVoiceSelect.value = prevVal;
      }
      updateActiveVoiceBadge();
    } catch (_) {
      updateActiveVoiceBadge();
    }
  }

  async function loadLiveAvatarList() {
    if (!dom.liveavatarSelect) return;
    try {
      const res = await fetch(`${API_BASE}/api/v1/interviews/liveavatar/avatars`);
      if (!res.ok) return;
      const data = await res.json();
      const avatars = data.avatars || [];

      if (data.configured && avatars.length > 0) {
        state.liveavatar.avatarsList = avatars;
        state.liveavatar.defaultAvatarId = data.default_avatar_id || avatars[0].avatar_id || "";
        state.liveavatar.avatarsById = {};
        avatars.forEach((av) => {
          state.liveavatar.avatarsById[av.avatar_id] = av;
        });

        const firstIcon = avatars[0].gender === "female" ? "👩 " : avatars[0].gender === "male" ? "👨 " : "";
        dom.liveavatarSelect.innerHTML = `<option value="">Avatar: Otomatik (${firstIcon}${escapeHtml(avatars[0].name)})</option>`;
        avatars.forEach((av) => {
          const opt = document.createElement("option");
          opt.value = av.avatar_id;
          const gIcon = av.gender === "female" ? "👩 " : av.gender === "male" ? "👨 " : "";
          opt.textContent = `${gIcon}${av.name || av.avatar_id}`;
          if (data.default_avatar_id && av.avatar_id === data.default_avatar_id) {
            opt.selected = true;
          }
          dom.liveavatarSelect.appendChild(opt);
        });
        dom.heygenStatusBadge.textContent = `LiveAvatar Ready (${avatars.length})`;
        updateActiveVoiceBadge();
        if (state.isConnected) {
          syncVoiceConfigToServer();
        }
        logTelemetry("LIVEAVATAR", "AVATARS_LOADED", `count=${avatars.length}`);
      } else if (!data.configured) {
        dom.liveavatarSelect.innerHTML = `<option value="">SVG Lip-Sync (API Key Yok)</option>`;
        updateActiveVoiceBadge();
      }
    } catch (_) {
      updateActiveVoiceBadge();
    }
  }

  async function disconnectLiveAvatar(silent = false) {
    const la = state.liveavatar;
    const sid = state.sessionId;

    if (la.room) {
      try {
        la.room.disconnect();
      } catch (_) {}
      la.room = null;
    }
    if (la.audioCtx) {
      la.audioCtx.close().catch(() => {});
      la.audioCtx = null;
    }
    la.analyser = null;
    la.freqData = null;
    la.remoteStream = null;
    la.connected = false;
    la.connecting = false;
    la.speakingActive = false;
    la.liveavatarSessionId = null;

    if (dom.heygenAvatarVideo) {
      dom.heygenAvatarVideo.srcObject = null;
    }
    if (dom.liveavatarAudioEl) {
      dom.liveavatarAudioEl.srcObject = null;
    }
    showLiveAvatarVideoMode(false);
    state.sync.heygenHasLiveStream = false;

    if (dom.connectHeygenBtn) {
      dom.connectHeygenBtn.textContent = "🎬 LiveAvatar Bağlan";
      dom.connectHeygenBtn.className =
        "text-xs px-3 py-1.5 rounded-xl bg-slate-800/90 hover:bg-indigo-600 text-slate-200 border border-slate-700/80 font-medium transition cursor-pointer";
    }
    if (dom.heygenStatusBadge) {
      dom.heygenStatusBadge.textContent = "Avatar Lip-Sync: Local 60FPS";
    }

    if (sid) {
      try {
        await fetch(`${API_BASE}/api/v1/interviews/${sid}/avatar/liveavatar/stop`, {
          method: "POST",
          keepalive: true,
        });
      } catch (_) {}
    }

    if (!silent) {
      logTelemetry("LIVEAVATAR", "DISCONNECTED", "LiveAvatar oturumu ve kredi akışı güvenli şekilde kapatıldı");
    }
  }

  async function connectLiveAvatar() {
    ensurePlaybackAudioContext();

    // Zaten bağlıysa tıklama oturumu güvenle kapatır (kredi tasarrufu)
    if (state.liveavatar.connected) {
      dom.connectHeygenBtn.disabled = true;
      dom.connectHeygenBtn.textContent = "⏳ Kapatılıyor...";
      await disconnectLiveAvatar(false);
      dom.connectHeygenBtn.disabled = false;
      return;
    }

    if (state.liveavatar.connecting) return;

    if (!state.sessionId) {
      await createAndConnectSession();
      if (!state.sessionId) return;
    }

    state.liveavatar.connecting = true;
    dom.connectHeygenBtn.disabled = true;
    dom.connectHeygenBtn.textContent = "⏳ LiveAvatar Başlatılıyor...";

    try {
      const selectedAvatarId = dom.liveavatarSelect ? dom.liveavatarSelect.value.trim() : "";
      const selectedAvatarMeta = getEffectiveSelectedAvatarMeta();
      const startRes = await fetch(
        `${API_BASE}/api/v1/interviews/${state.sessionId}/avatar/liveavatar/start`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            avatar_id: selectedAvatarId || null,
            avatar_name: selectedAvatarMeta.name || null,
            avatar_gender:
              selectedAvatarMeta.gender && selectedAvatarMeta.gender !== "unknown"
                ? selectedAvatarMeta.gender
                : null,
            voice_mode: state.voice.mode,
            voice_id: state.voice.mode === "manual" ? state.voice.selectedVoiceId : null,
          }),
        }
      );
      if (!startRes.ok) throw new Error(`HTTP ${startRes.status}`);
      const sessionData = await startRes.json();

      if (sessionData.resolved_voice_id) {
        const matchedPreset = findPresetVoiceById(sessionData.resolved_voice_id);
        state.voice.resolvedVoiceId = sessionData.resolved_voice_id;
        state.voice.resolvedVoiceName = sessionData.resolved_voice_name || state.voice.resolvedVoiceName;
        state.voice.resolvedGender = (matchedPreset && matchedPreset.gender) || sessionData.avatar_gender || state.voice.resolvedGender;
        updateActiveVoiceBadge({
          voice_id: sessionData.resolved_voice_id,
          voice_name: sessionData.resolved_voice_name,
          voice_mode: sessionData.voice_mode || state.voice.mode,
          gender: state.voice.resolvedGender,
        });
      }

      if (sessionData.is_mock || !sessionData.livekit_url || !sessionData.livekit_client_token) {
        const reason =
          sessionData.detail ||
          "LiveAvatar bağlantısı başlatılamadı; yerel 60 FPS SVG Avatar kullanılıyor.";
        dom.heygenStatusBadge.textContent = "Avatar Lip-Sync: Local 60FPS";
        dom.connectHeygenBtn.textContent = "🎬 LiveAvatar Bağlan";
        logTelemetry("LIVEAVATAR", "FALLBACK", reason);
        showToast(reason, sessionData.status === "error" ? "warning" : "info", 6500);
        return;
      }

      const LK = window.LivekitClient;
      if (!LK || !LK.Room) {
        throw new Error("LiveKit istemci kütüphanesi yüklenemedi (internet bağlantınızı kontrol edin).");
      }

      const room = new LK.Room({
        adaptiveStream: true,
        dynacast: true,
      });
      state.liveavatar.room = room;
      state.liveavatar.liveavatarSessionId = sessionData.liveavatar_session_id;
      state.liveavatar.avatarId = sessionData.avatar_id;

      room.on(LK.RoomEvent.TrackSubscribed, (track) => {
        if (track.kind === LK.Track.Kind.Video && dom.heygenAvatarVideo) {
          track.attach(dom.heygenAvatarVideo);
          showLiveAvatarVideoMode(true);
          dom.heygenStatusBadge.textContent = sessionData.is_sandbox
            ? "LiveAvatar Sandbox HD"
            : "LiveAvatar HD Live";
          updateSyncModeBadge(
            sessionData.is_sandbox ? "Sandbox HD Video" : "LiveAvatar HD A/V Lock",
            "emerald"
          );
          logTelemetry("LIVEAVATAR", "VIDEO_TRACK_LIVE", `avatar=${sessionData.avatar_id}`);
        } else if (track.kind === LK.Track.Kind.Audio && dom.liveavatarAudioEl) {
          track.attach(dom.liveavatarAudioEl);
          dom.liveavatarAudioEl.play().catch(() => {});
          if (track.mediaStreamTrack) {
            setupLiveAvatarRemoteAudioAnalyser(track.mediaStreamTrack);
          }
          logTelemetry("LIVEAVATAR", "AUDIO_TRACK_LIVE", "LiveKit 24kHz dudak senkronlu ses bağlı");
        }
      });

      room.on(LK.RoomEvent.Disconnected, () => {
        if (state.liveavatar.connected) {
          disconnectLiveAvatar(true);
        }
      });

      await room.connect(sessionData.livekit_url, sessionData.livekit_client_token);

      state.liveavatar.connected = true;
      state.sync.heygenHasLiveStream = true;
      dom.connectHeygenBtn.textContent = "⏹️ LiveAvatar Durdur";
      dom.connectHeygenBtn.className =
        "text-xs px-3 py-1.5 rounded-xl bg-rose-700 hover:bg-rose-600 text-white border border-rose-500/60 font-semibold transition cursor-pointer";
      dom.heygenStatusBadge.textContent = sessionData.is_sandbox
        ? "LiveAvatar Sandbox HD"
        : "LiveAvatar Connected";
      if (sessionData.sandbox_fallback && sessionData.detail) {
        showToast(sessionData.detail, "info", 5500);
      } else if (sessionData.is_sandbox) {
        showToast("🎬 LiveAvatar HD (Ücretsiz Sandbox — Wayne) bağlandı.", "success", 3600);
      } else {
        showToast("🎬 LiveAvatar HD görüntüsü bağlandı.", "success", 3000);
      }
      logTelemetry(
        "LIVEAVATAR",
        "CONNECTED",
        `la_session=${sessionData.liveavatar_session_id} mode=${sessionData.mode} sandbox=${Boolean(sessionData.is_sandbox)}`
      );
    } catch (err) {
      logTelemetry("ERR", "LIVEAVATAR_ERROR", err.message);
      showToast(`LiveAvatar bağlantı hatası: ${err.message}`, "error", 5500);
      await disconnectLiveAvatar(true);
      dom.connectHeygenBtn.textContent = "🎬 LiveAvatar Bağlan";
    } finally {
      state.liveavatar.connecting = false;
      dom.connectHeygenBtn.disabled = false;
    }
  }

  // Sekme kapandığında LiveAvatar kredilerinin boşa akmasını önle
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

  function applyCustomVoiceId() {
    if (!dom.customVoiceIdInput) return;
    const customId = dom.customVoiceIdInput.value.trim();
    if (!customId) {
      showToast("Lütfen geçerli bir ElevenLabs Voice ID yapıştırın.", "warning");
      return;
    }
    state.voice.mode = "manual";
    state.voice.selectedVoiceId = customId;
    syncVoiceConfigToServer();
    logTelemetry("VOICE", "CUSTOM_VOICE_APPLIED", `voice_id=${customId}`);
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

  async function submitCandidateCode() {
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

  // ============================================================================
  // 13. ROL ŞABLONLARI, KİŞİLİK MODLARI & İŞ İLANI (JD) ↔ CV BOŞLUK ANALİZİ (AŞAMA 8)
  // ============================================================================

  function updatePresetHintUI() {
    if (!dom.presetDescriptionHint) return;
    const preset = state.interviewConfig.presetsById[state.interviewConfig.presetId];
    const persona = state.interviewConfig.personasById[state.interviewConfig.personaId];
    const personaLabel = (persona && persona.badge) || "🎯 Standart";
    const desc = (preset && preset.description) || "Rol odaklı teknik ve davranışsal derinlemesine değerlendirme.";
    dom.presetDescriptionHint.textContent = `${personaLabel} • ${desc}`;
  }

  async function loadInterviewPresetsCatalog() {
    if (!dom.interviewPresetSelect || !dom.interviewerPersonaSelect) return;
    try {
      const res = await fetch(`${API_BASE}/api/v1/interviews/presets`);
      if (!res.ok) return;
      const data = await res.json();
      const presets = data.presets || [];
      const personas = data.personas || [];

      if (presets.length > 0) {
        const iconMap = {
          backend_senior: "⚙️",
          system_design: "🏗️",
          frontend_fullstack: "🎨",
          ai_ml_engineer: "🧠",
          behavioral_leadership: "💬",
        };
        state.interviewConfig.presetsById = {};
        dom.interviewPresetSelect.innerHTML = "";
        presets.forEach((p) => {
          state.interviewConfig.presetsById[p.id] = p;
          const opt = document.createElement("option");
          opt.value = p.id;
          opt.textContent = `${iconMap[p.id] || "📌"} ${p.short_label || p.name}`;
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
          opt.textContent = p.badge || p.name;
          if (p.id === state.interviewConfig.personaId) opt.selected = true;
          dom.interviewerPersonaSelect.appendChild(opt);
        });
      }

      updatePresetHintUI();
    } catch (_) {
      updatePresetHintUI();
    }
  }

  async function syncInterviewConfigToServer() {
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

  function renderJdGapAnalysis(gap) {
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

  async function analyzeJobDescription() {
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
      dom.analyzeJdBtn.innerHTML = `<span>⏳ İlan Analiz Ediliyor & pgvector'e Kaydediliyor...</span>`;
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
          title: `📋 İş İlanı (JD) Analizi Tamamlandı — %${data.gap_analysis.match_score} Uyum`,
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
        dom.analyzeJdBtn.innerHTML = `<span>📋 İlanı Analiz Et</span>`;
      }
    }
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

  // ============================================================================
  // 14. ADAPTİF ZORLUK MOTORU & CANLI SÜRE SAYACI (AŞAMA 9)
  // ============================================================================

  function formatDurationMMSS(totalSec) {
    const mins = Math.floor(Math.max(0, totalSec) / 60);
    const secs = Math.floor(Math.max(0, totalSec) % 60);
    return `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
  }

  function startInterviewTimer(reset = false) {
    if (reset) {
      state.adaptive.timerElapsedSec = 0;
    }
    if (dom.interviewTimerBadge) {
      dom.interviewTimerBadge.textContent = formatDurationMMSS(state.adaptive.timerElapsedSec);
    }
    if (state.adaptive.timerIntervalId) return;
    state.adaptive.timerRunning = true;
    state.adaptive.timerIntervalId = window.setInterval(() => {
      if (!state.adaptive.timerRunning) return;
      state.adaptive.timerElapsedSec += 1;
      if (dom.interviewTimerBadge) {
        dom.interviewTimerBadge.textContent = formatDurationMMSS(state.adaptive.timerElapsedSec);
      }
    }, 1000);
  }

  function toggleInterviewTimer() {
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

  function renderAdaptiveProgress(metrics) {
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

  async function fetchAdaptiveProgress() {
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

  async function syncDifficultyConfigToServer(selectedVal) {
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

  // ============================================================================
  // 15. CANLI KOD ÇALIŞTIRMA SANDBOX'I & HAZIR TEKNİK GÖREVLER (AŞAMA 10)
  // ============================================================================

  async function loadCodingChallenges() {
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

  function applySelectedChallengeTemplate() {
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

  function renderCodeExecutionOutput(res) {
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

  async function runCodeInSandbox() {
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

  // ============================================================================
  // 16. MÜLAKAT ANALİTİK PANOSU & KIYASLAMA MODALI (AŞAMA 11)
  // ============================================================================

  function closeAnalyticsModal() {
    if (!dom.analyticsModal) return;
    dom.analyticsModal.classList.add("hidden");
    dom.analyticsModal.classList.remove("flex");
  }

  async function loadAndRenderAnalyticsDashboard() {
    if (!dom.analyticsModalBody) return;
    dom.analyticsModalBody.innerHTML = `<p class="text-slate-400 italic">Analitik özet ve oturum telemetrisi hesaplanıyor...</p>`;

    try {
      const overviewPromise = fetch(`${API_BASE}/api/v1/interviews/analytics/overview?limit=30`).then((r) =>
        r.ok ? r.json() : null
      );
      const currentPromise = state.sessionId
        ? fetch(`${API_BASE}/api/v1/interviews/${state.sessionId}/analytics`).then((r) =>
            r.ok ? r.json() : null
          )
        : Promise.resolve(null);

      const [overview, currentAnalytics] = await Promise.all([overviewPromise, currentPromise]);
      if (!overview) throw new Error("Analitik verisi alınamadı.");

      const k = overview.kpis || {};
      const dims = overview.dimension_averages || {};
      const recDist = overview.recommendation_distribution || {};
      const trend = overview.score_trend || [];

      const dimBarsHtml = Object.values(dims)
        .map((d) => {
          const sc = Math.max(0, Math.min(100, Number(d.avg_score) || 0));
          return `
            <div class="space-y-1">
              <div class="flex items-center justify-between text-[11px]">
                <span class="text-slate-300">${escapeHtml(d.label || "-")}</span>
                <span class="font-mono text-cyan-300 font-bold">${sc}/100</span>
              </div>
              <div class="w-full h-1.5 rounded-full bg-slate-950 border border-slate-800 overflow-hidden">
                <div class="h-full bg-gradient-to-r from-indigo-500 to-cyan-400" style="width:${sc}%"></div>
              </div>
            </div>
          `;
        })
        .join("");

      const recBadgesHtml = Object.entries(recDist)
        .map(([label, cnt]) => {
          const cls =
            label === "Strong Hire"
              ? "bg-emerald-950 text-emerald-300 border-emerald-500/40"
              : label === "Hire"
              ? "bg-cyan-950 text-cyan-300 border-cyan-500/40"
              : label === "Lean Hire"
              ? "bg-amber-950 text-amber-300 border-amber-500/40"
              : "bg-rose-950 text-rose-300 border-rose-500/40";
          return `<span class="px-2.5 py-1 rounded-lg border text-[11px] font-semibold ${cls}">${escapeHtml(label)}: ${cnt}</span>`;
        })
        .join("");

      let activeSessionSectionHtml = "";
      if (currentAnalytics) {
        const ttfb = currentAnalytics.ttfb_stats || {};
        const barge = currentAnalytics.barge_in_stats || {};
        const prog = currentAnalytics.depth_progression || [];
        const depthBars =
          prog.length > 0
            ? prog
                .map((p) => {
                  const h = Math.max(12, Math.min(100, Number(p.depth_score) || 0));
                  return `<div class="flex flex-col items-center gap-1 flex-1 min-w-[28px]" title="Tur ${p.turn}: ${p.depth_score}/100 (${p.level})">
                    <div class="w-full h-16 bg-slate-950 border border-slate-800 rounded flex items-end p-0.5">
                      <div class="w-full rounded-sm bg-gradient-to-t from-indigo-600 to-emerald-400" style="height:${h}%"></div>
                    </div>
                    <span class="text-[9px] font-mono text-slate-400">T${p.turn}</span>
                  </div>`;
                })
                .join("")
            : `<p class="text-[11px] text-slate-500 italic">Henüz tur derinlik verisi birikmedi.</p>`;

        activeSessionSectionHtml = `
          <div class="p-4 rounded-xl bg-slate-950/70 border border-indigo-500/30 space-y-3">
            <div class="flex flex-wrap items-center justify-between gap-2">
              <h3 class="font-bold text-indigo-300 text-xs uppercase tracking-wider">
                🎯 Aktif Oturum Telemetrisi — ${escapeHtml(currentAnalytics.candidate_name)}
              </h3>
              <div class="flex flex-wrap gap-2 text-[11px] font-mono">
                <span class="px-2 py-0.5 rounded bg-slate-900 border border-slate-700 text-cyan-300">TTFB Ort: ${ttfb.avg_ms || 0}ms</span>
                <span class="px-2 py-0.5 rounded bg-slate-900 border border-slate-700 text-violet-300">P95: ${ttfb.p95_ms || 0}ms</span>
                <span class="px-2 py-0.5 rounded bg-slate-900 border border-slate-700 text-amber-300">Barge-In: ${barge.interruption_count || 0} (%${barge.interruption_rate_pct || 0})</span>
              </div>
            </div>
            <div>
              <div class="text-[10px] uppercase tracking-wider text-slate-400 mb-1.5">Tur Bazlı Yanıt Derinlik Trendi</div>
              <div class="flex items-end gap-1.5 overflow-x-auto">${depthBars}</div>
            </div>
          </div>
        `;
      }

      const tableRowsHtml =
        trend.length > 0
          ? trend
              .map((row) => {
                const scoreCell =
                  typeof row.overall_score === "number"
                    ? `<span class="font-mono font-bold text-emerald-300">${row.overall_score}/100</span>`
                    : `<span class="text-slate-500">—</span>`;
                const jdCell =
                  typeof row.jd_match_score === "number" ? `%${row.jd_match_score}` : "—";
                return `
                  <tr class="border-b border-slate-800/80 hover:bg-slate-800/30">
                    <td class="py-2 px-2 font-semibold text-slate-200">${escapeHtml(row.candidate_name)}</td>
                    <td class="py-2 px-2 text-slate-400 truncate max-w-[170px]">${escapeHtml(row.role_title)}</td>
                    <td class="py-2 px-2 text-center">${scoreCell}</td>
                    <td class="py-2 px-2 text-center font-mono text-cyan-300">${row.avg_depth_score || 0}</td>
                    <td class="py-2 px-2 text-center font-mono text-violet-300">${row.avg_ttfb_ms || 0}ms</td>
                    <td class="py-2 px-2 text-center font-mono text-amber-300">${row.interruption_count || 0}</td>
                    <td class="py-2 px-2 text-center font-mono text-slate-300">${jdCell}</td>
                    <td class="py-2 px-2 text-right whitespace-nowrap space-x-1">
                      <button type="button" data-replay-sid="${escapeHtml(row.session_id)}" class="analytics-replay-btn px-1.5 py-0.5 rounded bg-cyan-950 border border-cyan-500/40 text-cyan-200 hover:bg-cyan-800 text-[10px] cursor-pointer">🎬 Replay</button>
                      <a href="${API_BASE}/api/v1/interviews/${encodeURIComponent(row.session_id)}/report/export?format=json" target="_blank" class="px-1.5 py-0.5 rounded bg-violet-950 border border-violet-500/40 text-violet-200 hover:bg-violet-800 text-[10px]">JSON</a>
                      <a href="${API_BASE}/api/v1/interviews/${encodeURIComponent(row.session_id)}/report/export?format=html" target="_blank" class="px-1.5 py-0.5 rounded bg-slate-800 border border-slate-700 text-slate-200 hover:bg-slate-700 text-[10px]">PDF</a>
                    </td>
                  </tr>
                `;
              })
              .join("")
          : `<tr><td colspan="8" class="py-4 text-center text-slate-500 italic">Henüz kıyaslanacak mülakat oturumu yok.</td></tr>`;

      dom.analyticsModalBody.innerHTML = `
        <div class="grid grid-cols-2 md:grid-cols-4 gap-3">
          <div class="p-3.5 rounded-xl bg-slate-950 border border-slate-800">
            <div class="text-[10px] uppercase tracking-wider text-slate-400">Toplam Oturum</div>
            <div class="text-2xl font-extrabold text-white mt-0.5">${k.total_sessions || 0}</div>
            <div class="text-[10px] text-slate-500">${k.evaluated_sessions || 0} raporlu • ${k.total_turns || 0} tur</div>
          </div>
          <div class="p-3.5 rounded-xl bg-slate-950 border border-slate-800">
            <div class="text-[10px] uppercase tracking-wider text-slate-400">Ortalama Skor</div>
            <div class="text-2xl font-extrabold text-emerald-300 mt-0.5">${k.avg_overall_score || 0}<span class="text-xs text-slate-500 font-normal">/100</span></div>
            <div class="text-[10px] text-slate-500">En yüksek: ${k.best_score || 0}/100</div>
          </div>
          <div class="p-3.5 rounded-xl bg-slate-950 border border-slate-800">
            <div class="text-[10px] uppercase tracking-wider text-slate-400">Ortalama TTFB</div>
            <div class="text-2xl font-extrabold text-cyan-300 mt-0.5">${k.avg_ttfb_ms || 0}<span class="text-xs text-slate-500 font-normal"> ms</span></div>
            <div class="text-[10px] text-slate-500">Ort. Derinlik: ${k.avg_depth_score || 0}/100</div>
          </div>
          <div class="p-3.5 rounded-xl bg-slate-950 border border-slate-800">
            <div class="text-[10px] uppercase tracking-wider text-slate-400">Toplam Barge-In</div>
            <div class="text-2xl font-extrabold text-amber-300 mt-0.5">${k.total_interruptions || 0}</div>
            <div class="text-[10px] text-slate-500">Ort. JD Uyum: ${typeof k.avg_jd_match_score === "number" ? "%" + k.avg_jd_match_score : "—"}</div>
          </div>
        </div>

        ${activeSessionSectionHtml}

        <div class="grid grid-cols-1 md:grid-cols-2 gap-3">
          <div class="p-4 rounded-xl bg-slate-950/70 border border-slate-800 space-y-2.5">
            <h3 class="font-bold text-slate-200 text-xs uppercase tracking-wider">5 Boyutlu Ortalama Yetkinlik</h3>
            ${dimBarsHtml}
          </div>
          <div class="p-4 rounded-xl bg-slate-950/70 border border-slate-800 space-y-3">
            <h3 class="font-bold text-slate-200 text-xs uppercase tracking-wider">İşe Alım Öneri Dağılımı</h3>
            <div class="flex flex-wrap gap-2">${recBadgesHtml}</div>
          </div>
        </div>

        <div class="p-4 rounded-xl bg-slate-950/70 border border-slate-800 space-y-2">
          <h3 class="font-bold text-slate-200 text-xs uppercase tracking-wider">Mülakat Oturumları Kıyaslama Tablosu</h3>
          <div class="overflow-x-auto">
            <table class="w-full text-left text-[11px]">
              <thead>
                <tr class="text-slate-400 border-b border-slate-800">
                  <th class="py-2 px-2">Aday</th>
                  <th class="py-2 px-2">Pozisyon</th>
                  <th class="py-2 px-2 text-center">Skor</th>
                  <th class="py-2 px-2 text-center">Derinlik</th>
                  <th class="py-2 px-2 text-center">TTFB</th>
                  <th class="py-2 px-2 text-center">Kesme</th>
                  <th class="py-2 px-2 text-center">JD</th>
                  <th class="py-2 px-2 text-right">Dışa Aktar</th>
                </tr>
              </thead>
              <tbody>${tableRowsHtml}</tbody>
            </table>
          </div>
        </div>
      `;

      dom.analyticsModalBody.querySelectorAll(".analytics-replay-btn").forEach((btn) => {
        btn.addEventListener("click", () => {
          const targetSid = btn.getAttribute("data-replay-sid");
          closeAnalyticsModal();
          if (targetSid) openReplayModalForSession(targetSid);
        });
      });
    } catch (err) {
      dom.analyticsModalBody.innerHTML = `<p class="text-rose-400">Analitik verileri yüklenemedi: ${escapeHtml(err.message)}</p>`;
    }
  }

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

  // ============================================================================
  // 17. SESSION REPLAY STUDIO & YAPAY ZEKA KOÇLUK MODALI (AŞAMA 12)
  // ============================================================================

  function stopReplayPlayback() {
    state.replay.playing = false;
    if (state.replay.timerId) {
      window.clearTimeout(state.replay.timerId);
      state.replay.timerId = null;
    }
    if ("speechSynthesis" in window) {
      try {
        window.speechSynthesis.cancel();
      } catch (_) {}
    }
    if (dom.replayPlayToggleBtn) {
      dom.replayPlayToggleBtn.textContent = "▶ Oynat";
    }
  }

  function closeReplayModal() {
    stopReplayPlayback();
    if (!dom.replayModal) return;
    dom.replayModal.classList.add("hidden");
    dom.replayModal.classList.remove("flex");
  }

  function speakReplayTurnIfEnabled(turn) {
    if (!dom.replayVoiceToggle || !dom.replayVoiceToggle.checked) return;
    if (!("speechSynthesis" in window) || !turn) return;
    try {
      window.speechSynthesis.cancel();
      const text = `Soru: ${turn.interviewer_question}. Aday yanıtı: ${turn.candidate_answer}`;
      const utt = new SpeechSynthesisUtterance(text);
      utt.lang = "tr-TR";
      utt.rate = 1.05;
      window.speechSynthesis.speak(utt);
    } catch (_) {}
  }

  function renderReplayTimelineAndBody() {
    const payload = state.replay.payload;
    if (!payload || !dom.replayTimelineBar || !dom.replayModalBody) return;

    const turns = payload.turns || [];
    const summary = payload.replay_summary || {};
    if (dom.replayModalSubtitle) {
      dom.replayModalSubtitle.textContent = `${payload.candidate_name} • ${payload.role_title} • ${summary.total_turns || 0} Tur • Ort. Derinlik: ${summary.avg_depth_score || 0}/100`;
    }

    if (turns.length === 0) {
      dom.replayTimelineBar.innerHTML = `<span class="text-[11px] text-slate-500 italic">Bu oturumda henüz aday yanıtı bulunmuyor.</span>`;
      dom.replayModalBody.innerHTML = `<div class="p-6 text-center text-slate-400">Tekrar oynatma ve yapay zeka koçluğu için mülakatta en az bir soru-cevap turu tamamlanmalıdır.</div>`;
      return;
    }

    state.replay.currentIdx = Math.max(0, Math.min(turns.length - 1, state.replay.currentIdx));

    dom.replayTimelineBar.innerHTML = turns
      .map((t, idx) => {
        const isActive = idx === state.replay.currentIdx;
        const depth = Number(t.depth_score) || 0;
        const baseCls =
          depth >= 75
            ? "bg-emerald-950/70 border-emerald-500/40 text-emerald-200"
            : depth >= 50
            ? "bg-amber-950/70 border-amber-500/40 text-amber-200"
            : "bg-rose-950/70 border-rose-500/45 text-rose-200";
        const ringCls = isActive ? "ring-2 ring-cyan-400 scale-[1.03]" : "opacity-80 hover:opacity-100";
        const bargeMark = t.was_interrupted ? " ⚡" : "";
        const coachMark = t.coaching ? " ✨" : "";
        return `<button type="button" data-replay-idx="${idx}" class="replay-pill px-2.5 py-1 rounded-lg border text-[11px] font-mono transition cursor-pointer ${baseCls} ${ringCls}">T${t.turn_index} • ${depth}${bargeMark}${coachMark}</button>`;
      })
      .join("");

    dom.replayTimelineBar.querySelectorAll(".replay-pill").forEach((btn) => {
      btn.addEventListener("click", () => {
        stopReplayPlayback();
        state.replay.currentIdx = Number(btn.getAttribute("data-replay-idx")) || 0;
        renderReplayTimelineAndBody();
        speakReplayTurnIfEnabled(turns[state.replay.currentIdx]);
      });
    });

    const turn = turns[state.replay.currentIdx];
    const coach = turn.coaching;

    let coachingCardHtml = "";
    if (coach) {
      const verdictCls =
        coach.verdict === "Güçlü Yanıt"
          ? "bg-emerald-950 text-emerald-300 border-emerald-500/40"
          : coach.verdict === "Geliştirilebilir"
          ? "bg-amber-950 text-amber-300 border-amber-500/40"
          : "bg-rose-950 text-rose-300 border-rose-500/40";
      const workedLi = (coach.what_worked || [])
        .map((w) => `<li class="text-emerald-200">✓ ${escapeHtml(w)}</li>`)
        .join("");
      const missedLi = (coach.missed_opportunities || [])
        .map((m) => `<li class="text-amber-200">• ${escapeHtml(m)}</li>`)
        .join("");

      coachingCardHtml = `
        <div class="p-4 rounded-xl bg-violet-950/25 border border-violet-500/40 space-y-3">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <span class="font-bold text-violet-300 text-xs uppercase tracking-wider">🧠 AI Koçluk — Bu Soruya Nasıl Daha Güçlü Yanıt Verilebilirdi?</span>
            <span class="px-2.5 py-0.5 rounded-full border text-[11px] font-bold ${verdictCls}">${escapeHtml(coach.verdict || "-")}</span>
          </div>
          <div class="grid grid-cols-1 md:grid-cols-2 gap-3">
            <div class="p-3 rounded-lg bg-emerald-950/30 border border-emerald-500/25 space-y-1">
              <div class="font-semibold text-emerald-300 text-[11px]">İyi Yaptıklarınız</div>
              <ul class="space-y-1 text-[11px]">${workedLi}</ul>
            </div>
            <div class="p-3 rounded-lg bg-amber-950/30 border border-amber-500/25 space-y-1">
              <div class="font-semibold text-amber-300 text-[11px]">Kaçırılan Fırsatlar</div>
              <ul class="space-y-1 text-[11px]">${missedLi}</ul>
            </div>
          </div>
          <div class="p-3 rounded-lg bg-slate-950/90 border border-cyan-500/35 space-y-1">
            <div class="font-semibold text-cyan-300 text-[11px]">💎 Daha Güçlü Örnek Yanıt</div>
            <p class="text-slate-200 leading-relaxed">${escapeHtml(coach.stronger_answer_rewrite || "")}</p>
          </div>
          ${
            coach.follow_up_drill_question
              ? `<div class="p-2.5 rounded-lg bg-slate-950/70 border border-slate-800 text-[11px] text-indigo-200"><strong>🎯 Pratik Takip Sorusu:</strong> ${escapeHtml(coach.follow_up_drill_question)}</div>`
              : ""
          }
        </div>
      `;
    } else {
      coachingCardHtml = `
        <div class="p-4 rounded-xl bg-slate-950/70 border border-dashed border-violet-500/40 flex flex-wrap items-center justify-between gap-3">
          <div>
            <div class="font-bold text-violet-300">🧠 Tur #${turn.turn_index} İçin Yapay Zeka Koçluğu</div>
            <p class="text-[11px] text-slate-400 mt-0.5">Bu turda kaçırılan metrik/trade-off fırsatlarını ve yeniden yazılmış güçlü yanıt örneğini üretin.</p>
          </div>
          <button id="coachSingleTurnBtn" type="button" class="px-3.5 py-2 rounded-xl bg-violet-600 hover:bg-violet-500 text-white font-semibold text-xs transition cursor-pointer">
            ✨ Bu Turu Analiz Et
          </button>
        </div>
      `;
    }

    const actionPlanHtml =
      state.replay.actionPlan && state.replay.actionPlan.length > 0
        ? `
          <div class="p-3.5 rounded-xl bg-indigo-950/30 border border-indigo-500/30 space-y-1.5">
            <div class="font-bold text-indigo-300 text-[11px] uppercase tracking-wider">📌 Öncelikli 3 Adımlı Gelişim Planı</div>
            <ul class="space-y-1 text-[11px] text-slate-200">
              ${state.replay.actionPlan.map((a) => `<li>• ${escapeHtml(a)}</li>`).join("")}
            </ul>
          </div>
        `
        : "";

    dom.replayModalBody.innerHTML = `
      <div class="flex flex-wrap items-center gap-2 text-[11px] font-mono">
        <span class="px-2 py-0.5 rounded bg-slate-950 border border-slate-700 text-cyan-300">Tur #${turn.turn_index}/${turns.length}</span>
        <span class="px-2 py-0.5 rounded bg-slate-950 border border-slate-700 text-indigo-300 uppercase">${escapeHtml(turn.stage)}</span>
        <span class="px-2 py-0.5 rounded bg-slate-950 border border-slate-700 text-violet-300">Seviye: ${escapeHtml(turn.difficulty_level)}</span>
        <span class="px-2 py-0.5 rounded bg-slate-950 border border-slate-700 text-emerald-300">Derinlik: ${turn.depth_score}/100</span>
        ${turn.ttfb_ms ? `<span class="px-2 py-0.5 rounded bg-slate-950 border border-slate-700 text-slate-300">TTFB: ${turn.ttfb_ms}ms</span>` : ""}
        ${turn.was_interrupted ? `<span class="px-2 py-0.5 rounded bg-amber-950 border border-amber-500/50 text-amber-300 font-bold">⚡ Barge-In / Söz Kesme</span>` : ""}
      </div>

      <div class="grid grid-cols-1 md:grid-cols-2 gap-3">
        <div class="p-3.5 rounded-xl bg-slate-950/80 border border-slate-800 space-y-1.5">
          <div class="font-bold text-cyan-300 text-[11px]">🤖 Mülakatçı Sorusu</div>
          <p class="text-slate-300 leading-relaxed whitespace-pre-wrap">${escapeHtml(turn.interviewer_question || "")}</p>
        </div>
        <div class="p-3.5 rounded-xl bg-indigo-950/35 border border-indigo-500/35 space-y-1.5">
          <div class="flex items-center justify-between">
            <span class="font-bold text-indigo-300 text-[11px]">🧑 Aday Yanıtı</span>
            <span class="text-[10px] font-mono text-slate-400">${turn.candidate_word_count || 0} kelime</span>
          </div>
          <p class="text-slate-100 leading-relaxed whitespace-pre-wrap">${escapeHtml(turn.candidate_answer || "")}</p>
        </div>
      </div>

      ${coachingCardHtml}
      ${actionPlanHtml}
    `;

    const singleBtn = document.getElementById("coachSingleTurnBtn");
    if (singleBtn) {
      singleBtn.addEventListener("click", () => requestTurnCoaching(turn.turn_index, singleBtn));
    }
  }

  async function openReplayModalForSession(targetSessionId) {
    const sid = targetSessionId || state.sessionId;
    if (!sid) {
      showToast("Önce bir mülakat oturumu başlatın veya geçmiş oturumlardan birini seçin.", "warning");
      return;
    }
    state.replay.sessionId = sid;
    state.replay.currentIdx = 0;
    state.replay.actionPlan = [];
    stopReplayPlayback();

    if (dom.replayModal) {
      dom.replayModal.classList.remove("hidden");
      dom.replayModal.classList.add("flex");
    }
    if (dom.replayModalBody) {
      dom.replayModalBody.innerHTML = `<p class="text-slate-400 italic">Oturum zaman çizelgesi yükleniyor...</p>`;
    }

    try {
      const res = await fetch(`${API_BASE}/api/v1/interviews/${encodeURIComponent(sid)}/replay`);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      state.replay.payload = await res.json();
      renderReplayTimelineAndBody();
    } catch (err) {
      if (dom.replayModalBody) {
        dom.replayModalBody.innerHTML = `<p class="text-rose-400">Replay verisi yüklenemedi: ${escapeHtml(err.message)}</p>`;
      }
    }
  }

  async function requestTurnCoaching(turnIndex, btnEl) {
    if (!state.replay.sessionId) return;
    if (btnEl) {
      btnEl.disabled = true;
      btnEl.textContent = "⏳ Koçluk Üretiliyor...";
    }
    try {
      const res = await fetch(
        `${API_BASE}/api/v1/interviews/${encodeURIComponent(state.replay.sessionId)}/replay/coach`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ turn_index: turnIndex, force_refresh: false }),
        }
      );
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      if (data.coaching && state.replay.payload && Array.isArray(state.replay.payload.turns)) {
        const target = state.replay.payload.turns.find((t) => t.turn_index === turnIndex);
        if (target) {
          target.coaching = data.coaching;
          target.has_cached_coaching = true;
        }
      }
      renderReplayTimelineAndBody();
      logTelemetry("REST", "REPLAY_TURN_COACHED", `turn=${turnIndex}`);
    } catch (err) {
      logTelemetry("ERR", "REPLAY_COACH_ERROR", err.message);
      showToast(`Koçluk Hatası: ${err.message}`, "error");
    }
  }

  async function requestFullSessionCoaching() {
    if (!state.replay.sessionId) return;
    if (dom.coachAllTurnsBtn) {
      dom.coachAllTurnsBtn.disabled = true;
      dom.coachAllTurnsBtn.textContent = "⏳ Tüm Turlar Analiz Ediliyor...";
    }
    try {
      const res = await fetch(
        `${API_BASE}/api/v1/interviews/${encodeURIComponent(state.replay.sessionId)}/replay/coach`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ turn_index: null, force_refresh: false }),
        }
      );
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      const map = data.turn_coaching || {};
      if (state.replay.payload && Array.isArray(state.replay.payload.turns)) {
        state.replay.payload.turns.forEach((t) => {
          if (map[String(t.turn_index)]) {
            t.coaching = map[String(t.turn_index)];
            t.has_cached_coaching = true;
          }
        });
      }
      state.replay.actionPlan = data.action_plan || [];
      renderReplayTimelineAndBody();
      logTelemetry("REST", "REPLAY_FULL_COACHED", `turns=${data.total_coached_turns || 0}`);
    } catch (err) {
      logTelemetry("ERR", "REPLAY_FULL_COACH_ERROR", err.message);
      showToast(`Toplu Koçluk Hatası: ${err.message}`, "error");
    } finally {
      if (dom.coachAllTurnsBtn) {
        dom.coachAllTurnsBtn.disabled = false;
        dom.coachAllTurnsBtn.textContent = "✨ Tüm Turları Koçla";
      }
    }
  }

  function scheduleNextReplayStep() {
    if (!state.replay.playing || !state.replay.payload) return;
    const turns = state.replay.payload.turns || [];
    if (state.replay.currentIdx >= turns.length - 1) {
      stopReplayPlayback();
      return;
    }
    state.replay.timerId = window.setTimeout(() => {
      if (!state.replay.playing) return;
      state.replay.currentIdx += 1;
      renderReplayTimelineAndBody();
      speakReplayTurnIfEnabled(turns[state.replay.currentIdx]);
      scheduleNextReplayStep();
    }, 4500);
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
      dom.replayPlayToggleBtn.textContent = "⏸ Duraklat";
      speakReplayTurnIfEnabled(turns[state.replay.currentIdx]);
      scheduleNextReplayStep();
    });
  }
  if (dom.coachAllTurnsBtn) {
    dom.coachAllTurnsBtn.addEventListener("click", requestFullSessionCoaching);
  }

  // ============================================================================
  // 18. 2 AŞAMALI SADE AKIŞ: LOBİ → MÜLAKAT ODASI & AÇILIR ÇEKMECE YÖNETİCİSİ
  // ============================================================================

  const DRAWER_TITLES = {
    dialogue: "💬 Sohbet Geçmişi",
    code: "💻 Canlı Kodlama Editörü",
    cv: "📄 CV, İş İlanı & İlerleme",
    settings: "⚙️ Ses, Avatar & Ayarlar",
  };
  let activeDrawerTab = null;

  function pauseInterviewTimer() {
    state.adaptive.timerRunning = false;
    if (dom.toggleTimerBtn) {
      dom.toggleTimerBtn.classList.add("text-amber-300");
      dom.toggleTimerBtn.classList.remove("text-emerald-300");
    }
  }

  function showLobbyView() {
    if (dom.lobbyView) dom.lobbyView.classList.remove("hidden");
    if (dom.roomView) dom.roomView.classList.add("hidden");
    if (dom.roomHeaderMeta) {
      dom.roomHeaderMeta.classList.add("hidden");
      dom.roomHeaderMeta.classList.remove("sm:flex");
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

  function showRoomView() {
    if (dom.lobbyView) dom.lobbyView.classList.add("hidden");
    if (dom.roomView) dom.roomView.classList.remove("hidden");
    if (dom.roomHeaderMeta) {
      dom.roomHeaderMeta.classList.add("hidden", "sm:flex");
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

  function closeRoomDrawer() {
    activeDrawerTab = null;
    if (dom.roomDrawer) dom.roomDrawer.classList.add("hidden");
    document.querySelectorAll(".drawer-toggle-btn").forEach((btn) => {
      btn.classList.remove("bg-indigo-600", "text-white", "border-indigo-400");
      btn.classList.add("bg-slate-800/80", "text-slate-200");
    });
  }

  function openRoomDrawer(tabName) {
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

  function toggleRoomDrawer(tabName) {
    if (activeDrawerTab === tabName) {
      closeRoomDrawer();
    } else {
      openRoomDrawer(tabName);
    }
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

  // Tek Tıkla Mülakata Başla (Oturum + CV Yükleme + Oda Geçişi + Medya/Karşılama)
  async function launchInterviewFromLobby() {
    ensurePlaybackAudioContext();
    const selectedFile = dom.resumeFileInput && dom.resumeFileInput.files && dom.resumeFileInput.files[0];

    if (dom.startSessionBtn) {
      dom.startSessionBtn.disabled = true;
      dom.startSessionBtn.innerHTML = `<span>⏳ Oturum hazırlanıyor...</span>`;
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
          dom.startSessionBtn.innerHTML = `<span>📄 CV analiz ediliyor...</span>`;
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
          title: `🧑 ${(dom.candidateNameInput && dom.candidateNameInput.value.trim()) || "Aday"}`,
          text: greetingPrompt,
          badge: cvUploaded ? "📄 CV ile Başlandı" : "Başlangıç",
        });
        sendWsJson({
          type: "candidate_input",
          text: greetingPrompt,
        });
      }
    } finally {
      if (dom.startSessionBtn) {
        dom.startSessionBtn.disabled = false;
        dom.startSessionBtn.innerHTML = `<span>🚀 Mülakata Başla</span>`;
      }
    }
  }

  // Sürükle-Bırak PDF CV Yükleme & Dosya Temizleme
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
      if (state.ws && state.ws.readyState === WebSocket.OPEN) {
        try {
          state.ws.close();
        } catch (_) {}
      }
      showLobbyView();
    });
  }

  if (dom.endInterviewBtn) {
    dom.endInterviewBtn.addEventListener("click", async () => {
      stopAllInterviewerAudioImmediately();
      pauseInterviewTimer();
      if (state.mediaStream) stopMediaDevices();
      if (state.liveavatar.connected) await disconnectLiveAvatar(true);
      await openEvaluationReportModal();
    });
  }

  // Hızlı Başlangıç (Quick-Start) Örnek Yanıt Çipleri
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
      const promptText = chip.getAttribute("data-quick-prompt");
      if (promptText && dom.candidateInputBox) {
        dom.candidateInputBox.value = promptText;
        await sendCandidateText(false);
      }
    });
  });

  function closeShortcutsModal() {
    if (!dom.shortcutsModal) return;
    dom.shortcutsModal.classList.add("hidden");
    dom.shortcutsModal.classList.remove("flex");
  }

  function openShortcutsModal() {
    if (!dom.shortcutsModal) return;
    dom.shortcutsModal.classList.remove("hidden");
    dom.shortcutsModal.classList.add("flex");
  }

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

  // Global Erişilebilirlik & Klavye Kısayolları (Esc, Alt+I, Alt+M, ?)
  window.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      if (techCheckOpen) closeTechCheck();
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

  // Başlangıç telemetri kaydı
  logTelemetry("SYS", "STUDIO_READY", `API=${API_BASE} | WS=${WS_BASE}`);
})();
