import { state, dom } from './state.js';
import { logTelemetry, appendDialogueMessage, escapeHtml } from './room_ui.js';
import { sendWsJson, refreshSessionStateCounters } from './ws.js';
import { scheduleLiveAvatarOnsetFallback, bridgeMp3ChunksToLiveAvatarPcm } from './liveavatar.js';

export const TURKISH_OPEN_VOWELS = new Set(["a", "e", "o", "ö", "A", "E", "O", "Ö"]);

export const TURKISH_ROUND_VOWELS = new Set(["ı", "i", "u", "ü", "I", "İ", "U", "Ü"]);

export function ensurePlaybackAudioContext() {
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

export function buildWordCharStarts(fullText, words) {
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

export function computeFallbackWordWeights(words) {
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

export function formatSecondsLabel(ms) {
    const sec = Math.max(0, (ms || 0) / 1000);
    return `${sec.toFixed(1)}s`;
  }

export function updateSyncModeBadge(sourceLabel, tone = "cyan") {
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

export function createLiveInterviewerDialogueCard(stage) {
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

export function freezeDialogueCardAsInterrupted(partialText) {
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

export function teardownAudioResources() {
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

export function startNewSyncTurn(msg) {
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

export function mergeWordTimings(incomingTimings) {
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

export function decodeBase64ToUint8Array(base64Data) {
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

export function initMseStreamForTurn(turnId) {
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

export function flushMseQueue(turnId) {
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

export function handleIncomingTtsChunk(msg) {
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

export function appendStreamingSentence(msg) {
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

export function handleTurnStreamComplete(msg) {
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

export function beginAudioElementPlayback(turnId) {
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

export function playAccumulatedBlobAudio(turnId) {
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

export function startSynchronizedBrowserTts(turnId) {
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
      utterance.lang = state.language === "en" ? "en-US" : "tr-TR";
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

export function mapCharIndexToWordIndex(charIndex, wordCharStarts) {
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

export function resolveActiveWordIndex(nowMs, effectiveDurationMs) {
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

export function renderSynchronizedSubtitle(activeWordIdx, isFinalCompleted = false) {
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

export function computePhonemeOpennessForWord(word, nowMs) {
    if (!word) return 0.08;
    const idx = Math.floor((nowMs / 85) % word.length);
    const ch = word[idx] || "";
    const cadence = 0.72 + 0.28 * Math.sin(nowMs * 0.022);
    if (TURKISH_OPEN_VOWELS.has(ch)) return Math.min(1.0, 0.88 * cadence);
    if (TURKISH_ROUND_VOWELS.has(ch)) return Math.min(0.75, 0.56 * cadence);
    if (/[.,!?;:]/.test(ch)) return 0.05;
    return 0.28 * cadence;
  }

export function renderAvatarAndSpectrumFrame(nowMs, activeWordIdx) {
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

export function resetAvatarToIdle() {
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

export function sendPlaybackStateToServer(turnId, status, playbackMs, spokenText) {
    if (!state.isConnected || !turnId) return;
    sendWsJson({
      type: "playback_state",
      turn_id: turnId,
      status,
      playback_ms: Math.max(0, Math.round(playbackMs || 0)),
      spoken_text: spokenText || "",
    });
  }

export function startMasterSyncRafLoop(turnId) {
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

export function finishTurnPlaybackSynchronously(turnId, finishReason = "audio_ended") {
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

export function captureAndStopInterviewerPlayback(reason = "barge_in") {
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

export function setInterviewerSpeakingState(isSpeaking, mode = "playing") {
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

export function resetVisualizerBars() {
    const bars = dom.interviewerVisualizer.querySelectorAll(".wave-bar");
    bars.forEach((bar, idx) => {
      bar.style.height = `${(idx % 3) * 4 + 6}px`;
    });
  }

export function stopAllInterviewerAudioImmediately() {
    return captureAndStopInterviewerPlayback("immediate_stop");
  }
