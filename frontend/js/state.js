

export const isFileProtocol = window.location.protocol === "file:";

export const API_BASE = isFileProtocol ? "http://localhost:8000" : window.location.origin;

export const WS_BASE = isFileProtocol
    ? "ws://localhost:8000"
    : `${window.location.protocol === "https:" ? "wss:" : "ws:"}//${window.location.host}`;

export const state = {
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
    techCheckCameraId: "",
    techCheckMicId: "",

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

    // Kimlik Doğrulama & Multi-Tenant Şirket Çalışma Alanı Durumu (P-01)
    auth: {
      token: "",
      user: null,
      organization: null,
      organizations: [],
      pendingVerificationToken: "",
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

export const dom = {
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
    roomQuickChipsRow: document.getElementById("roomQuickChipsRow"),
    endInterviewBtn: document.getElementById("endInterviewBtn"),
    roomDrawer: document.getElementById("roomDrawer"),
    roomDrawerTitle: document.getElementById("roomDrawerTitle"),
    closeRoomDrawerBtn: document.getElementById("closeRoomDrawerBtn"),
    drawerPickCvBtn: document.getElementById("drawerPickCvBtn"),
  };
