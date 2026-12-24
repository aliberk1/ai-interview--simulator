import { API_BASE, state, dom } from './state.js';
import { showToast, logTelemetry, escapeHtml } from './room_ui.js';
import { createAndConnectSession, sendWsJson } from './ws.js';
import { ensurePlaybackAudioContext, updateSyncModeBadge, playAccumulatedBlobAudio, sendPlaybackStateToServer, startMasterSyncRafLoop, finishTurnPlaybackSynchronously, setInterviewerSpeakingState } from './audio_sync.js';

export function startLiveAvatarMasterSync(turnId, triggerSource = "agent.speak_started") {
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

export function scheduleLiveAvatarOnsetFallback(turnId) {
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

export function handleLiveAvatarServerEvent(msg) {
    const evType = msg.event_type || "";
    const activeTurnId = state.sync.turnId;
    if (msg.turn_id && msg.turn_id !== activeTurnId) return;
    if (msg.event_id?.startsWith('turn-') && msg.event_id !== activeTurnId) return;
    logTelemetry("LIVEAVATAR", evType || "event", `turn=${activeTurnId || "-"} state=${msg.state || "-"}`);

    if (evType === "agent.speak_started") {
      state.liveavatar.speakingActive = true;
      if (activeTurnId && state.sync.phase === "buffering") {
        startLiveAvatarMasterSync(activeTurnId, "agent.speak_started");
      }
    } else if (evType === "agent.speak_ended") {
      state.liveavatar.speakingActive = false;
      if (activeTurnId && state.sync.serverStreamComplete && state.sync.phase === "playing") {
        finishTurnPlaybackSynchronously(activeTurnId, "liveavatar_speak_ended");
      }
    } else if (evType === "agent.speak_interrupted") {
      state.liveavatar.speakingActive = false;
    }
  }

export function uint8ArrayToBase64(bytes) {
    let binary = "";
    const chunkSize = 0x8000;
    for (let i = 0; i < bytes.length; i += chunkSize) {
      binary += String.fromCharCode.apply(null, bytes.subarray(i, i + chunkSize));
    }
    return btoa(binary);
  }

export async function decodeAvatarPcm(mp3Chunks) {
      const mp3Blob = new Blob(mp3Chunks, { type: "audio/mpeg" });
      const arrayBuf = await mp3Blob.arrayBuffer();
      const decodeCtx = state.playbackAudioCtx || new OfflineAudioContext(1, 1, 24000);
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

      const floatSamples = rendered.getChannelData(0);
      const pcmBytes = new Uint8Array(floatSamples.length * 2);
      const view = new DataView(pcmBytes.buffer);
      for (let i = 0; i < floatSamples.length; i++) {
        const s = Math.max(-1, Math.min(1, floatSamples[i]));
        view.setInt16(i * 2, s < 0 ? s * 0x8000 : s * 0x7fff, true);
      }

      return pcmBytes;
}

export async function bridgeMp3ChunksToLiveAvatarPcm(turnId, mp3Chunks) {
    if (!state.liveavatar.connected || !state.isConnected || !mp3Chunks || mp3Chunks.length === 0) {
      playAccumulatedBlobAudio(turnId);
      return;
    }

    try {
      const pcmBytes = await decodeAvatarPcm(mp3Chunks);
      if (state.sync.turnId !== turnId || state.sync.phase === "interrupted") return;
      const actualMs = Math.round(pcmBytes.length / 48);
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

export function showLiveAvatarVideoMode(isLiveVideo) {
    if (dom.liveavatarVideoStage) {
      dom.liveavatarVideoStage.classList.toggle("hidden", !isLiveVideo);
    }
    if (dom.svgAvatarContainer) {
      dom.svgAvatarContainer.classList.toggle("hidden", isLiveVideo);
    }
  }

export function setupLiveAvatarRemoteAudioAnalyser(mediaStreamTrack) {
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

export function findPresetVoiceById(voiceId) {
    const clean = (voiceId || "").trim();
    return (state.voice.presets || []).find((v) => v.voice_id === clean) || null;
  }

export function getEffectiveSelectedAvatarMeta() {
    const rawId = dom.liveavatarSelect ? dom.liveavatarSelect.value.trim() : "";
    const id = rawId || state.liveavatar.defaultAvatarId || state.liveavatar.avatarsList[0]?.avatar_id || "";
    return state.liveavatar.avatarsById[id] || { avatar_id: id, name: "", gender: "unknown" };
  }

export function computeLocalResolvedVoice() {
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

export function updateActiveVoiceBadge(resolvedInfo) {
    if (state.natural) return;
    if (!dom.activeVoiceBadge) return;
    const info = resolvedInfo || computeLocalResolvedVoice();
    const modeTag = info.voice_mode === "manual" ? "Manuel" : "Oto";
    dom.activeVoiceBadge.textContent = `${info.voice_name || "Ses"} (${modeTag})`;
    dom.activeVoiceBadge.title = `Aktif ElevenLabs Sesi: ${info.voice_name} | Mod: ${modeTag} | ID: ${info.voice_id || state.voice.resolvedVoiceId || "-"}`;
  }

export async function syncVoiceConfigToServer() {
    if (state.natural) return;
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

export async function loadVoiceCatalog() {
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

        const buildOpts = (list) =>
          list
            .map(
              (v) =>
                `<option value="${escapeHtml(v.voice_id)}">${escapeHtml(v.name)} — ${escapeHtml(v.style || "")}</option>`
            )
            .join("");

        dom.ttsVoiceSelect.innerHTML =
          `<option value="auto">Ses: Otomatik (Avatara Göre)</option>` +
          `<optgroup label="Kadın Sesleri (TR)">${buildOpts(femaleVoices)}</optgroup>` +
          `<optgroup label="Erkek Sesleri (TR)">${buildOpts(maleVoices)}</optgroup>` +
          `<optgroup label="Özel"><option value="custom">Özel Voice ID Gir...</option></optgroup>`;
        dom.ttsVoiceSelect.value = prevVal;
      }
      updateActiveVoiceBadge();
    } catch (_) {
      updateActiveVoiceBadge();
    }
  }

export async function loadLiveAvatarList() {
    if (!dom.liveavatarSelect) return;
    try {
      const res = await fetch(`${API_BASE}/api/v1/interviews/liveavatar/avatars`);
      if (!res.ok) return;
      const data = await res.json();
      const avatars = data.avatars || [];

      if (data.configured && (avatars.length || data.default_avatar_id)) {
        const previous = dom.liveavatarSelect.value;
        state.liveavatar.avatarsList = avatars;
        state.liveavatar.defaultAvatarId = data.default_avatar_id || avatars[0]?.avatar_id || "";
        state.liveavatar.avatarsById = {};
        avatars.forEach((av) => {
          state.liveavatar.avatarsById[av.avatar_id] = av;
        });

        const defaultId = state.liveavatar.defaultAvatarId;
        const defaultName = state.liveavatar.avatarsById[defaultId]?.name || defaultId;
        // Keep automatic selection empty so the server resolves its current default.
        dom.liveavatarSelect.replaceChildren(new Option(`Otomatik (${defaultName})`, ""));
        const lobbyOption = document.querySelector('#naturalVideo option[value="liveavatar"]');
        if (lobbyOption) lobbyOption.textContent = `LiveAvatar HD · LITE · ${defaultName}`;
        avatars.forEach((av) => {
          const opt = document.createElement("option");
          opt.value = av.avatar_id;
          opt.textContent = `${av.name || av.avatar_id}`;
          opt.selected = av.avatar_id === previous;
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

export async function disconnectLiveAvatar(silent = false, stopServer = true) {
    const la = state.liveavatar;
    const sid = state.sessionId;

    la.connected = false;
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
      dom.connectHeygenBtn.textContent = "LiveAvatar Bağlan";
      dom.connectHeygenBtn.className =
        "text-xs px-3 py-1.5 rounded-xl bg-slate-800/90 hover:bg-indigo-600 text-slate-200 border border-slate-700/80 font-medium transition cursor-pointer";
    }
    if (dom.heygenStatusBadge) {
      dom.heygenStatusBadge.textContent = "Avatar Lip-Sync: Local 60FPS";
    }

    if (sid && stopServer) {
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

export async function connectLiveAvatar() {
    if (!state.natural) ensurePlaybackAudioContext();

    // Zaten bağlıysa tıklama oturumu güvenle kapatır (kredi tasarrufu)
    if (state.liveavatar.connected) {
      dom.connectHeygenBtn.disabled = true;
      dom.connectHeygenBtn.textContent = "Kapatılıyor...";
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
    const sid = state.sessionId;
    const natural = state.natural;
    dom.connectHeygenBtn.disabled = true;
    dom.connectHeygenBtn.textContent = "LiveAvatar Başlatılıyor...";

    try {
      const selectedAvatarId = dom.liveavatarSelect ? dom.liveavatarSelect.value.trim() : "";
      const selectedAvatarMeta = getEffectiveSelectedAvatarMeta();
      const startRes = await fetch(
        `${API_BASE}/api/v1/interviews/${state.sessionId}/avatar/liveavatar/start`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            ...(natural ? { mode: "LITE" } : {
              voice_mode: state.voice.mode,
              voice_id: state.voice.mode === "manual" ? state.voice.selectedVoiceId : null,
            }),
            avatar_id: selectedAvatarId || null,
            avatar_name: selectedAvatarId && selectedAvatarMeta.name || null,
            avatar_gender:
              selectedAvatarId && selectedAvatarMeta.gender && selectedAvatarMeta.gender !== "unknown"
                ? selectedAvatarMeta.gender
                : null,
          }),
        }
      );
      if (!startRes.ok) throw new Error(`HTTP ${startRes.status}`);
      const sessionData = await startRes.json();
      if (sid !== state.sessionId || !state.liveavatar.connecting || (natural && state.finished)) {
        await fetch(`${API_BASE}/api/v1/interviews/${sid}/avatar/liveavatar/stop`, {method:'POST'});
        return;
      }
      if (natural && (!sessionData.ws_connected || sessionData.is_mock || !sessionData.livekit_url || !sessionData.livekit_client_token)) {
        throw new Error((sessionData.detail || "HD bağlantısı kurulamadı.") + " GPT-Live sesi ve yerel avatar kullanılacak.");
      }

      if (!natural && sessionData.resolved_voice_id) {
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
        dom.connectHeygenBtn.textContent = "LiveAvatar Bağlan";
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
      let resolveVideo;
      const videoReady = new Promise(resolve => { resolveVideo = resolve; });

      room.on(LK.RoomEvent.TrackSubscribed, (track) => {
        if (state.liveavatar.room !== room) return;
        if (track.kind === LK.Track.Kind.Video && dom.heygenAvatarVideo) {
          dom.heygenAvatarVideo.muted = true;
          track.attach(dom.heygenAvatarVideo);
          resolveVideo(true);
          showLiveAvatarVideoMode(true);
          dom.heygenStatusBadge.textContent = sessionData.is_sandbox
            ? "LiveAvatar Sandbox HD"
            : "LiveAvatar HD Live";
          updateSyncModeBadge(
            sessionData.is_sandbox ? "Sandbox HD Video" : "LiveAvatar HD A/V Lock",
            "emerald"
          );
          logTelemetry("LIVEAVATAR", "VIDEO_TRACK_LIVE", `avatar=${sessionData.avatar_id}`);
        } else if (!natural && track.kind === LK.Track.Kind.Audio && dom.liveavatarAudioEl) {
          track.attach(dom.liveavatarAudioEl);
          dom.liveavatarAudioEl.play().catch(() => {});
          if (track.mediaStreamTrack) {
            setupLiveAvatarRemoteAudioAnalyser(track.mediaStreamTrack);
          }
          logTelemetry("LIVEAVATAR", "AUDIO_TRACK_LIVE", "LiveKit 24kHz dudak senkronlu ses bağlı");
        }
      });

      room.on(LK.RoomEvent.Disconnected, () => {
        resolveVideo(false);
        if (state.liveavatar.room === room && state.liveavatar.connected) {
          const notified = natural && sendWsJson({type:'natural_avatar_stop', disconnected:true});
          disconnectLiveAvatar(true, !notified);
        }
      });

      await room.connect(sessionData.livekit_url, sessionData.livekit_client_token);
      if (natural && !await Promise.race([videoReady, new Promise(resolve => setTimeout(() => resolve(false), 12000))])) {
        throw new Error("Avatar görüntüsü gelmedi.");
      }
      if (state.liveavatar.room !== room) return;

      state.liveavatar.connected = true;
      state.sync.heygenHasLiveStream = true;
      dom.connectHeygenBtn.textContent = "LiveAvatar Durdur";
      dom.connectHeygenBtn.className =
        "text-xs px-3 py-1.5 rounded-xl bg-rose-700 hover:bg-rose-600 text-white border border-rose-500/60 font-semibold transition cursor-pointer";
      dom.heygenStatusBadge.textContent = sessionData.is_sandbox
        ? "LiveAvatar Sandbox HD"
        : "LiveAvatar Connected";
      if (sessionData.sandbox_fallback && sessionData.detail) {
        showToast(sessionData.detail, "info", 5500);
      } else if (sessionData.is_sandbox) {
        showToast("LiveAvatar HD (Ücretsiz Sandbox — Wayne) bağlandı.", "success", 3600);
      } else {
        const name = sessionData.avatar_name || sessionData.avatar_id || "";
        showToast(`LiveAvatar HD bağlandı. ${name}`.trim(), "success", 3000);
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
      dom.connectHeygenBtn.textContent = "LiveAvatar Bağlan";
    } finally {
      state.liveavatar.connecting = false;
      dom.connectHeygenBtn.disabled = false;
    }
  }

export function applyCustomVoiceId() {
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
