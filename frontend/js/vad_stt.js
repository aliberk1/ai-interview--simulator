import { createCalibration } from './vad_calibration.js';
import { state, dom } from './state.js';
import { showToast, logTelemetry, appendDialogueMessage } from './room_ui.js';
import { sendWsJson } from './ws.js';
import { ensurePlaybackAudioContext, freezeDialogueCardAsInterrupted, captureAndStopInterviewerPlayback } from './audio_sync.js';
import { startFacialAffectAnalysis, stopFacialAffectAnalysis } from './facial_affect.js';

export async function toggleCameraAndMicrophone() {
    if (state.mediaStream) {
      stopMediaDevices();
      return;
    }

    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        video: {
          width: { ideal: 1280 },
          height: { ideal: 720 },
          ...(state.techCheckCameraId
            ? { deviceId: { ideal: state.techCheckCameraId } }
            : { facingMode: "user" }),
        },
        audio: {
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
          ...(state.techCheckMicId ? { deviceId: { ideal: state.techCheckMicId } } : {}),
        },
      });

      const track = stream.getAudioTracks()[0];
      const actual = track?.getSettings?.() || {};
      const supported = navigator.mediaDevices.getSupportedConstraints?.() || {};
      const capabilities = track?.getCapabilities?.() || {};
      const processing = ["echoCancellation", "noiseSuppression", "autoGainControl"].map(key =>
        [key, {supported: Boolean(supported[key]), capability: capabilities[key] ?? null, active: actual[key] ?? null}]
      );
      logTelemetry("MEDIA", "AUDIO_PROCESSING", JSON.stringify(Object.fromEntries(processing)));
      state.mediaStream = stream;
      state.isCameraEnabled = true;
      state.isMicEnabled = true;

      dom.candidateVideo.srcObject = stream;
      dom.cameraPlaceholderOverlay.classList.add("hidden");

      dom.toggleMediaBtn.innerHTML = `<span>Cihazları kapat</span>`;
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
      configureSpeech(state.streamingAvailable);

      // 5. Gerçek zamanlı MediaPipe Yüz İfadesi & Göz Teması Analizini başlat
      startFacialAffectAnalysis(dom.candidateVideo);
    } catch (err) {
      logTelemetry("ERR", "MEDIA_ACCESS_DENIED", err.message);
      showToast(`Kamera/Mikrofon erişimi sağlanamadı: ${err.message}`, "error");
    }
  }

export function stopMediaDevices() {
    stopPcmStream();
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
    stopFacialAffectAnalysis();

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
    dom.toggleMediaBtn.innerHTML = `<span>Cihazları aç</span>`;
    dom.toggleMediaBtn.className =
      "px-3 py-2 rounded-xl bg-emerald-600 hover:bg-emerald-500 text-white text-xs font-semibold transition flex items-center gap-1.5 shadow-lg shadow-emerald-600/20 cursor-pointer";

    dom.toggleCameraBtn.disabled = true;
    dom.toggleMicBtn.disabled = true;
    dom.candidateMicDot.className = "w-2.5 h-2.5 rounded-full bg-slate-500";
    dom.micLevelBar.style.width = "0%";
    dom.micLevelText.textContent = "0.000 RMS";

    logTelemetry("MEDIA", "STOPPED", "Kamera ve mikrofon kapatıldı");
  }

export async function initiateWebRTCOffer() {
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

export function setupWebAudioVadAnalyser(stream) {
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

    const calibrate = createCalibration();
    let lastVoice = -Infinity;
    state.vadSpeechFrames = 0;
    state.vadVoiceRecent = false;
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
      const threshold = calibrate(now, rms, state.isMicEnabled, state.isInterviewerSpeaking, state.headphones, state.vadThreshold);
      const aboveThreshold = rms > threshold && state.isMicEnabled;
      const label = threshold.toFixed(3);
      if (dom.vadThresholdValueLabel.textContent !== label) {
        dom.vadThresholdValueLabel.textContent = label;
        dom.vadThresholdMarker.style.left = Math.min(99, threshold * 400) + "%";
      }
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
      if (confirmedSpeech && state.isMicEnabled) lastVoice = now;
      state.vadVoiceRecent = now - lastVoice < 1200;

      if (confirmedSpeech) {
        dom.candidateStageCard.classList.add("candidate-speaking-glow");
        updateVadBadge("Konuşma Onaylandı", "speech");
      } else if (aboveThreshold && !isSpeechLike) {
        dom.candidateStageCard.classList.remove("candidate-speaking-glow");
        updateVadBadge("Gürültü Filtrelendi", "noise");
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

export function triggerImmediateVadBargeIn(sourceReason = "manual_vad", rmsValue = 0) {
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

export function startAudioChunkStreamer(stream) {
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
      if (!state.streamingStt && (state.currentRms > 0.012 || state.vadConfirmedSpeaking || state.latestInterimTranscript)) {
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

export function blobToBase64Payload(blob) {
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

export async function flushUtteranceAudioToServerStt(browserTranscript = "") {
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
        title: `${dom.candidateNameInput.value || "Aday"} (Hibrit STT)`,
        text: browserTranscript,
        badge: snapshot && snapshot.wasSpeaking ? "Hibrit Barge-In" : "Hibrit Ses",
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

let generation = 0;
const loadedContexts = new WeakMap();

function stopPcmStream() {
    generation++;
    if (state.pcmCapture) {
      state.pcmCapture.port.onmessage = null;
      state.pcmCapture.disconnect();
      state.pcmSource.disconnect();
      state.pcmCapture = state.pcmSource = null;
      if (state.isConnected) sendWsJson({type: "stt_stream_stop"});
    }
    if (state.streamingStt) state.isSttActive = false;
    state.streamingStt = false;
}

export async function configureSpeech(available) {
    state.streamingAvailable = Boolean(available);
    stopPcmStream();
    if (!state.mediaStream || !state.isMicEnabled) return;
    const ctx = state.audioContext;
    if (!available || !ctx?.audioWorklet || !state.isConnected) {
      if (!state.speechRecognition) startBrowserSpeechRecognition();
      return;
    }
    stopBrowserSpeechRecognition();
    const current = generation;
    try {
      if (!loadedContexts.has(ctx)) {
        loadedContexts.set(ctx, ctx.audioWorklet.addModule("/frontend/js/pcm_capture.js"));
      }
      await loadedContexts.get(ctx);
      if (generation !== current || !state.isMicEnabled || !state.isConnected) return;
      state.pcmSource = ctx.createMediaStreamSource(state.mediaStream);
      state.pcmCapture = new AudioWorkletNode(ctx, "interview-pcm", {channelCount: 1, channelCountMode: "explicit"});
      state.pcmCapture.port.onmessage = ({data}) => {
        if (!state.isMicEnabled || !state.isConnected || current !== generation) return;
        sendWsJson({type: "audio_chunk", streaming_stt: true, sample_rate: ctx.sampleRate,
          audio_base64: btoa(String.fromCharCode(...new Uint8Array(data)))});
      };
      state.pcmSource.connect(state.pcmCapture);
      state.pcmCapture.connect(ctx.destination);
      state.utteranceAudioBlobs = [];
      state.streamingStt = state.isSttActive = true;
      dom.sttLiveBadge.textContent = "Deepgram";
    } catch {
      if (generation === current) configureSpeech(false);
    }
}

export function startBrowserSpeechRecognition() {
    const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SpeechRec) {
      dom.sttLiveBadge.textContent = "STT Desteklenmiyor";
      return;
    }

    const recognition = new SpeechRec();
    recognition.lang = (state.language || dom.interviewLanguage.value) === "en" ? "en-US" : "tr-TR";
    recognition.continuous = true;
    recognition.interimResults = true;

    recognition.onstart = () => {
      state.isSttActive = true;
      dom.sttLiveBadge.textContent = `Yazıya dökülüyor (${recognition.lang})`;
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

      if (state.isInterviewerSpeaking && !state.headphones && state.analyserNode && !state.vadVoiceRecent) return;
      if (interimText.trim()) {
        state.latestInterimTranscript = interimText.trim();
        dom.candidateInterimTranscript.textContent = `"${state.latestInterimTranscript}..."`;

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
        dom.sttLiveBadge.textContent = "Yazıya dökme kapalı";
      }
    };

    state.speechRecognition = recognition;
    try {
      recognition.start();
    } catch (_) {}
  }

export function stopBrowserSpeechRecognition() {
    if (state.speechRecognition) {
      try {
        state.speechRecognition.onresult = null;
        state.speechRecognition.onend = null;
        state.speechRecognition.stop();
      } catch (_) {}
      state.speechRecognition = null;
    }
    state.isSttActive = false;
    dom.sttLiveBadge.textContent = "Yazıya dökme kapalı";
    dom.sttLiveBadge.className =
      "text-[10px] px-2 py-0.5 rounded bg-slate-900/90 text-slate-400 border border-slate-700 font-medium";
  }

export function handleCandidateFinalSpeech(transcriptText) {
    if (!transcriptText) return;
    ensurePlaybackAudioContext();

    // Hibrit Sunucu STT aktifse ve gerçek mikrofon ses kaydı biriktiyse tam ses kaydıyla gönder
    if (
      !state.streamingStt && dom.hybridServerSttToggle &&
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
      title: `${dom.candidateNameInput.value || "Aday"} (Mikrofon STT)`,
      text: transcriptText,
      badge: snapshot && snapshot.wasSpeaking ? "Canlı Ses Barge-In" : "Canlı Ses",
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
