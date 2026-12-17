import { API_BASE, state, dom } from "./state.js";

let techCheckOpen = false;
let techCheckRequest = 0;
let techCheckStream = null;
let techCheckAudioContext = null;
let techCheckFrame = null;
let techCheckPingAbort = null;
let techCheckSpeakerContext = null;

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
    ["videoinput", dom.techCheckCameraSelect, state.techCheckCameraId, "Kamera"],
    ["audioinput", dom.techCheckMicSelect, state.techCheckMicId, "Mikrofon"],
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
  const video = { width: { ideal: 1280 }, height: { ideal: 720 }, ...(state.techCheckCameraId ? { deviceId: { exact: state.techCheckCameraId } } : {}) };
  const audio = { echoCancellation: true, noiseSuppression: true, autoGainControl: true, ...(state.techCheckMicId ? { deviceId: { exact: state.techCheckMicId } } : {}) };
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
    state.techCheckCameraId = cameraTrack.getSettings().deviceId || state.techCheckCameraId;
  }
  if (micTrack) {
    state.techCheckMicId = micTrack.getSettings().deviceId || state.techCheckMicId;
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

export function closeTechCheck() {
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
  state.techCheckCameraId = dom.techCheckCameraSelect.value;
  startTechCheckMedia();
});
dom.techCheckMicSelect.addEventListener("change", () => {
  state.techCheckMicId = dom.techCheckMicSelect.value;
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


export function isTechCheckOpen() {
  return techCheckOpen;
}

(function mountWarmupStep() {
  const host = dom.techCheckModal && dom.techCheckModal.querySelector(".space-y-4, .p-5, .p-4");
  if (!host || host.querySelector("[data-warmup-card]")) return;
  const card = document.createElement("div");
  card.setAttribute("data-warmup-card", "1");
  card.className = "p-3 rounded-xl bg-slate-950 border border-slate-800 space-y-2 text-xs";
  card.innerHTML = `
    <div class="font-semibold text-cyan-300">Opsiyonel Isınma Sorusu (30 sn · Puanlanmaz)</div>
    <p class="text-slate-300">Son dönemde severek kullandığınız bir aracı veya yeni öğrendiğiniz bir konuyu 30 saniyede sesli olarak deneyin. Bu adım Scorecard puanına dahil edilmez.</p>
    <div class="flex items-center gap-2">
      <button type="button" data-warmup-start class="px-3 py-1 rounded bg-indigo-600 text-white font-semibold cursor-pointer">30 sn Isınmayı Başlat</button>
      <span data-warmup-timer class="font-mono text-emerald-300"></span>
    </div>
  `;
  host.appendChild(card);
  let timerId = null;
  card.querySelector("[data-warmup-start]")?.addEventListener("click", () => {
    clearInterval(timerId);
    let left = 30;
    const out = card.querySelector("[data-warmup-timer]");
    out.textContent = `00:${left}`;
    timerId = setInterval(() => {
      left -= 1;
      out.textContent = left > 0 ? `00:${String(left).padStart(2, "0")}` : "Isınma tamamlandı · Hazırsınız!";
      if (left <= 0) {
        clearInterval(timerId);
        if (state.sessionId) {
          fetch(`${API_BASE}/api/v1/interviews/${encodeURIComponent(state.sessionId)}/warmup`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ skipped: false, duration_seconds: 30 }),
          }).catch(() => {});
        }
      }
    }, 1000);
  });
})();
