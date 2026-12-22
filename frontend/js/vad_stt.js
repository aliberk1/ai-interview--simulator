import { createCalibration } from './vad_calibration.js';
import { SpeechTurn } from './turn_control.js';
import { API_BASE, state, dom } from './state.js';
import { showToast, logTelemetry, appendDialogueMessage } from './room_ui.js';
import { sendWsJson } from './ws.js';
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

      if (state.finished) {
        stream.getTracks().forEach(t => t.stop());
        return;
      }
      const track = stream.getAudioTracks()[0];
      if (track) track.enabled = Boolean(state.floorOpen && state.isConnected);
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
    suspendSpeech();
    if (state.vadAnimationFrame) {
      cancelAnimationFrame(state.vadAnimationFrame);
      state.vadAnimationFrame = null;
    }
    if (state.audioContext) {
      state.audioContext.close().catch(() => {});
      state.audioContext = null;
    }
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

    const calibrate = createCalibration();
    let frames = 0;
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

      // Bar yüzdesi (0.25 RMS -> %100 tam ölçek)
      const pct = Math.min(100, Math.round((rms / 0.25) * 100));
      dom.micLevelBar.style.width = `${pct}%`;
      dom.micLevelText.textContent = `${rms.toFixed(3)} RMS`;

      const now = performance.now();
      const enabled = canListen();
      const threshold = calibrate(now, rms, enabled);
      frames = enabled && rms > threshold && speechRatio >= 0.42 ? Math.min(12, frames + 1) : Math.max(0, frames - 2);
      const speaking = enabled && frames >= 5;
      dom.candidateStageCard.classList.toggle("candidate-speaking-glow", speaking);
      if (speaking) {
        turn.voice(now);
        transcription?.abort();
      }
      if (enabled) {
        dom.longAnswerHint.hidden = !turn.long(now);
        // Let a new speech onset settle before committing the previous phrase.
        if (frames === 0 && turn.ready(now) && (turn.preview || state.mediaRecorder)) {
          commitSpeech();
        } else {
          const draft = turn.nextDraft(now);
          if (draft !== undefined) sendWsJson({type:'speech_preview', transcript:draft, turn_id:state.floorTurn});
        }
      }
      state.vadAnimationFrame = requestAnimationFrame(measureRmsLoop);
    }

    state.vadAnimationFrame = requestAnimationFrame(measureRmsLoop);
  }

const turn = new SpeechTurn();
let transcription = null;

function canListen() {
  return state.floorOpen && state.isConnected && state.isMicEnabled && state.mediaStream && !state.finished;
}

export function suspendSpeech() {
  if (turn.draft && state.floorOpen && state.isConnected) {
    sendWsJson({type:'speech_preview', transcript:'', turn_id:state.floorTurn});
  }
  for (const track of state.mediaStream?.getAudioTracks() || []) track.enabled = false;
  stopPcmStream();
  stopBrowserSpeechRecognition();
  const recorder = state.mediaRecorder;
  state.mediaRecorder = null;
  if (recorder) {
    recorder.ondataavailable = null;
    if (recorder.state !== 'inactive') recorder.stop();
  }
  state.utteranceAudioBlobs = [];
  turn.reset();
  transcription?.abort();
  transcription = null;
  dom.candidateInterimTranscript.textContent = '';
  dom.longAnswerHint.hidden = true;
}

export function acceptSpeech(text, final) {
  if (!canListen() || !text?.trim()) return;
  transcription?.abort();
  turn.receive(text.trim(), final, performance.now());
  dom.candidateInterimTranscript.textContent = turn.preview;
}

async function commitSpeech() {
  if (transcription || !canListen() || turn.checked === turn.last) return;
  const current = generation;
  const last = turn.last;
  const preview = turn.preview;
  let text = preview;
  let timeout;
  try {
    if ((!preview || turn.interim) && state.mediaRecorder && state.utteranceAudioBlobs.length) {
      const request = new AbortController();
      transcription = request;
      // Don't block a usable local transcript on a slow second recognition pass.
      if (preview) timeout = setTimeout(() => request.abort(), 350);
      const data = new FormData();
      data.append('file', new Blob(state.utteranceAudioBlobs, {type: state.recorderMimeType}), 'speech.webm');
      data.append('language', state.language || 'tr');
      data.append('fallback_transcript', preview);
      const res = await fetch(API_BASE + '/api/v1/interviews/' + state.sessionId + '/stt/transcribe',
        {method:'POST', body:data, signal:request.signal});
      if (res.ok) text = (await res.json()).text?.trim() || preview;
    }
  } catch {
    // The local transcript remains usable if the server is unavailable.
  } finally {
    clearTimeout(timeout);
    if (generation === current) transcription = null;
  }
  if (!canListen() || generation !== current || last !== turn.last || preview !== turn.preview) return;
  turn.checked = last;
  if (!text) {
    turn.reset();
    return;
  }
  if (sendWsJson({type:'audio_chunk', transcript:text, is_final:true, long_answer:turn.long(last), rms_energy:state.currentRms, turn_id:state.floorTurn})) {
    appendDialogueMessage({role:'candidate', title:dom.candidateNameInput.value || 'Aday', text, badge:'Canlı Ses'});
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

    recorder.ondataavailable = event => {
      if (canListen() && event.data?.size && state.mediaRecorder === recorder) {
        // Keep the container header and every fragment through the whole answer.
        state.utteranceAudioBlobs.push(event.data);
      }
    };

    try {
      recorder.start(200);
    } catch (_) {}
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
    suspendSpeech();
    if (!canListen()) return;
    for (const track of state.mediaStream.getAudioTracks()) track.enabled = true;
    const ctx = state.audioContext;
    if (!available || !ctx?.audioWorklet || !state.isConnected) {
      if (dom.hybridServerSttToggle.checked) startAudioChunkStreamer(state.mediaStream);
      startBrowserSpeechRecognition();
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
        if (!canListen() || current !== generation) return;
        sendWsJson({type: "audio_chunk", streaming_stt: true, turn_id: state.floorTurn, sample_rate: ctx.sampleRate,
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

      if (state.speechRecognition !== recognition || !canListen()) return;
      if (finalText.trim()) acceptSpeech(finalText, true);
      if (interimText.trim()) acceptSpeech(interimText, false);
    };

    recognition.onerror = () => {};
    recognition.onend = () => {
      // Mikrofon hala açıksa kesintisiz devam et
      if (canListen() && state.speechRecognition === recognition) {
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
        state.speechRecognition.onstart = null;
        state.speechRecognition.onresult = null;
        state.speechRecognition.onend = null;
        state.speechRecognition.abort();
      } catch (_) {}
      state.speechRecognition = null;
    }
    state.isSttActive = false;
    dom.sttLiveBadge.textContent = "Yazıya dökme kapalı";
    dom.sttLiveBadge.className =
      "text-[10px] px-2 py-0.5 rounded bg-slate-900/90 text-slate-400 border border-slate-700 font-medium";
  }
