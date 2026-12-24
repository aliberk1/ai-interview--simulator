import { API_BASE, state, dom } from './state.js';
import { sendWsJson } from './ws.js';
import { connectLiveAvatar, disconnectLiveAvatar, showLiveAvatarVideoMode, uint8ArrayToBase64 } from './liveavatar.js';
import { SimliVideo } from './simli.js';
import { createCameraPreview } from './camera.js';
import { startFacialAffectAnalysis, stopFacialAffectAnalysis } from './facial_affect.js';
import { showToast, logTelemetry } from './room_ui.js';
import { renderAvatarAndSpectrumFrame, resetAvatarToIdle, resetVisualizerBars } from './audio_sync.js';

const el = id => document.getElementById(id);
const mode = el('conversationMode');
const controls = el('naturalControls');
const audio = el('naturalAudio');
const connectButton = el('naturalConnect');
const cameraChoice = el('naturalCamera');
const preview = createCameraPreview(state, dom, showToast, (active, video) => {
  if (active) void startFacialAffectAnalysis(video);
  else stopFacialAffectAnalysis();
});
const muteButton = el('naturalMute');
const playButton = el('naturalPlay');
const videoChoice = el('naturalVideo');
const budgetLabel = el('avatarBudget');
const demoButton = el('liveAvatarDemo');
function showVideoHint() {
  el('liveAvatarDemoHint').hidden = videoChoice.value !== 'liveavatar';
}
videoChoice.addEventListener('change', showVideoHint);
demoButton.addEventListener('click', () => {
  const current = Number(dom.durationMinutes.value);
  if (!current || current === 30) {
    dom.durationMinutes.value = '15';
  }
  videoChoice.value = 'liveavatar';
  showVideoHint();
  showToast(`${dom.durationMinutes.value} dakika ve LiveAvatar HD seçildi. Mikrofonu açtığınızda görüşme başlar.`, 'success');
});
const portrait = el('interviewerPortrait');
const poses = ['0% 0%', '100% 0%', '0% 100%', '100% 100%'];
let portraitReady = false;
let provider = 'local', hdActive = false, simli = null;
let context, capture, frame;
let peer, stream, timer;
let captions = {};
let generation = 0;

async function updateChoice() {
  const natural = mode.value === 'natural';
  el('naturalInfo').hidden = el('naturalVoiceField').hidden = !natural;
  document.documentElement.classList.toggle('natural-choice', natural);
  if (!natural) return;
  const status = el('naturalStatus');
  status.textContent = 'Sunucu yapılandırması kontrol ediliyor…';
  try {
    const response = await fetch(API_BASE + '/health', {cache:'no-store'});
    const health = await response.json();
    const avatar = health.providers?.avatar;
    videoChoice.querySelector('[value="simli"]').disabled = !avatar?.simli_configured;
    videoChoice.querySelector('[value="liveavatar"]').disabled = !avatar?.liveavatar_configured;
    demoButton.hidden = !avatar?.liveavatar_configured;
    el('naturalPortrait').textContent = '';
    if (health.features?.interviewer_image) {
      const image = new Image();
      image.onload = () => {
        portraitReady = true;
        portrait.style.backgroundImage = 'url("' + image.src + '")';
        portrait.hidden = !state.natural;
        el('naturalPortrait').textContent = 'Yerel avatar için ElevenLabs görseli hazır.';
      };
      image.src = '/frontend/interviewer.png';
    }
    status.textContent = health.features?.natural_interview
      ? 'API kullanımı ücretlidir. Mikrofonla bağlandığınızda görüşme başlar.'
      : 'Sunucuda OPENAI_API_KEY eksik. Anahtarı ekleyip sunucuyu yeniden başlatın veya Standart mülakatı seçin.';
  } catch {
    status.textContent = 'Bağlantı durumu doğrulanamadı.';
  }
}
mode.addEventListener('change', updateChoice);
updateChoice();

function status(text) {
  el('naturalConnection').textContent = text;
}

export function setConversationMode(enabled, voice) {
  state.natural = enabled;
  portrait.hidden = !enabled || !portraitReady;
  provider = enabled && !videoChoice.selectedOptions[0]?.disabled ? videoChoice.value : 'local';
  document.documentElement.classList.toggle('natural-room', enabled);
  document.documentElement.classList.toggle('natural-hd', provider === 'liveavatar');
  el('standardVoiceLabel').textContent = enabled ? 'Avatar görüntüsü' : 'Avatar & Ses';
  controls.hidden = !enabled;
  captions = {};
  if (enabled) {
    el('liveSpokenSubtitle').textContent = 'Mülakatçının sözleri burada görünecek.';
    stopNatural();
    dom.activeVoiceBadge.textContent = 'GPT-Live · ' + voice;
    dom.activeVoiceBadge.title = 'OpenAI GPT-Live';
    dom.heygenStatusBadge.textContent = provider === 'simli' ? 'Simli AI' : provider === 'liveavatar' ? 'LiveAvatar HD' : 'Yerel avatar';
  }
}

function micStatus() {
  const enabled = stream?.getAudioTracks()[0]?.enabled;
  muteButton.textContent = enabled ? 'Mikrofonu kapat' : 'Mikrofonu aç';
  dom.candidateMicDot.style.backgroundColor = enabled ? '#39d98a' : '';
  const visual = simli ? 'Simli AI' : hdActive ? 'LiveAvatar HD' : portraitReady ? 'ElevenLabs görseli' : 'Yerel avatar';
  status('GPT-Live · ' + visual + (enabled ? ' · Dinliyorum.' : ' · Mikrofon kapalı.'));
}

function stopVideo(stopServer = true) {
  hdActive = false;
  budgetLabel.hidden = true;
  if (simli) {
    const old = simli;
    simli = null;
    old.close();
    showLiveAvatarVideoMode(false);
    el('avatarVideoLabel').textContent = 'CANLI AVATAR HD';
  }
  if (capture) {
    capture.port.onmessage = null;
    capture.disconnect();
    capture = null;
  }
  if (state.liveavatar.connected || state.liveavatar.connecting) disconnectLiveAvatar(true, stopServer);
  dom.liveavatarSelect.disabled = false;
  dom.heygenStatusBadge.textContent = 'Yerel avatar';
}

// Only the GPT remote track feeds the analyser and optional video pipeline.
// The audio element is the sole audible output, regardless of avatar availability.
async function followVoice(track, pc) {
  const ctx = context;
  if (!ctx || peer !== pc) return;
  const source = ctx.createMediaStreamSource(new MediaStream([track]));
  const analyser = ctx.createAnalyser();
  analyser.fftSize = 256;
  analyser.smoothingTimeConstant = 0.45;
  source.connect(analyser);
  const remote = {analyser, freqData:new Uint8Array(analyser.frequencyBinCount)};
  function draw() {
    if (peer !== pc) return;
    renderAvatarAndSpectrumFrame(ctx.currentTime * 1000, 0, remote);
    if (portraitReady && !hdActive && !simli) {
      portrait.style.backgroundPosition = poses[Math.min(3, Math.round(state.sync.smoothedMouth * 3))];
    }
    frame = requestAnimationFrame(draw);
  }
  draw();
  if (!hdActive && !simli) return;
  await ctx.audioWorklet.addModule('/frontend/js/pcm_capture.js');
  if (peer !== pc || (!hdActive && !simli)) return;
  const node = capture = new AudioWorkletNode(ctx, 'interview-pcm', {
    channelCount:1, channelCountMode:'explicit', processorOptions:{frameBytes:simli ? 2048 : 8192},
  });
  let speaking = false, quietFrames = 0;
  node.port.onmessage = ({data}) => {
    if (peer !== pc || node !== capture || (!hdActive && !simli)) return;
    const samples = new Int16Array(data);
    const quiet = !samples.some(value => Math.abs(value) > 100);
    if (quiet && !speaking) return;
    quietFrames = quiet ? quietFrames + 1 : 0;
    if (quietFrames >= 2) {
      if (hdActive) sendWsJson({type:'natural_avatar_pcm', end:true});
      speaking = false;
      return;
    }
    speaking = true;
    if (simli) simli.send(data);
    else if (hdActive) sendWsJson({type:'natural_avatar_pcm', pcm:uint8ArrayToBase64(new Uint8Array(data))});
  };
  source.connect(node);
  // The capture worklet emits messages only and writes no samples to its output.
  node.connect(ctx.destination);
}

export function stopNatural(detail = '') {
  generation++;
  preview.stop();
  stopFacialAffectAnalysis();
  dom.toggleCameraBtn.disabled = true;
  connectButton.textContent = cameraChoice.checked ? 'Kamera ve mikrofonla bağlan' : 'Mikrofonla bağlan';
  clearTimeout(timer);
  const prev = peer;
  peer = null;
  prev?.close();
  stream?.getTracks().forEach(track => track.stop());
  stream = null;
  audio.srcObject = null;
  stopVideo();
  cancelAnimationFrame(frame);
  context?.close().catch(() => {});
  context = null;
  resetAvatarToIdle();
  portrait.style.backgroundPosition = poses[0];
  resetVisualizerBars();
  captions = {};
  connectButton.hidden = false;
  connectButton.disabled = false;
  muteButton.hidden = playButton.hidden = true;
  dom.candidateMicDot.style.backgroundColor = '';
  dom.raiseHandBtn.disabled = true;
  state.handRaised = false;
  dom.raiseHandBtn.textContent = '✋ El Kaldır';
  dom.raiseHandBtn.setAttribute('aria-pressed', 'false');
  controls.hidden = state.finished || !state.natural;
  status(detail || 'Mikrofonla bağlandığınızda sesli görüşme başlar.');
}

function failure(text) {
  if (peer && state.isConnected) sendWsJson({type:'natural_stop'});
  stopNatural(text);
}

async function play() {
  const id = generation;
  try {
    context?.resume().catch(() => {});
    await audio.play();
    if (id === generation) playButton.hidden = true;
  } catch {
    if (id === generation) playButton.hidden = false;
  }
}

async function start() {
  if (!state.natural || state.finished || !state.isConnected || peer || connectButton.disabled) return;
  const id = ++generation;
  try {
    context = new AudioContext({sampleRate:provider === 'simli' ? 16000 : 24000});
    context.resume().catch(() => {});
  } catch { context = null; }
  connectButton.disabled = true;
  status('Mikrofon izni bekleniyor…');
  try {
    const mic = await navigator.mediaDevices.getUserMedia({
      audio: {echoCancellation:true, noiseSuppression:true, autoGainControl:true}, video:false,
    });
    if (id !== generation) {
      mic.getTracks().forEach(track => track.stop());
      return;
    }
    stream = mic;
    dom.toggleCameraBtn.disabled = false;
    // Camera permission must never block GPT-Live or add video to its audio-only offer.
    if (cameraChoice.checked) void preview.toggle();
    if (provider === 'simli' && context?.audioWorklet && context.sampleRate === 16000 && window.LivekitClient?.Room) {
      status('Simli görüntüsü hazırlanıyor…');
      const video = simli = new SimliVideo(dom.heygenAvatarVideo, () => {
        if (video !== simli) return;
        stopVideo();
        status('Simli bağlantısı kesildi. GPT-Live sesi ve yerel avatarla devam ediliyor.');
      });
      if (!sendWsJson({type:'natural_simli_start'})) video.close();
      const ready = await video.ready;
      if (id !== generation) return;
      if (ready && simli === video) {
        el('avatarVideoLabel').textContent = 'SIMLI AI';
        dom.heygenStatusBadge.textContent = 'Simli AI';
        showLiveAvatarVideoMode(true);
      } else stopVideo();
    } else if (provider === 'liveavatar' && context?.audioWorklet && context.sampleRate === 24000) {
      status('LiveAvatar görüntüsü hazırlanıyor…');
      await connectLiveAvatar();
      if (id !== generation) return;
      hdActive = state.liveavatar.connected;
      dom.liveavatarSelect.disabled = hdActive;
    }
    if (provider === 'simli' && !simli) {
      showToast('Simli görüntüsü açılamadı. GPT-Live sesi ve yerel avatarla devam ediliyor.', 'warning');
    }
    const pc = peer = new RTCPeerConnection();
    const track = mic.getAudioTracks()[0];
    track.onended = () => { if (peer === pc) failure('Mikrofon bağlantısı kesildi.'); };
    pc.addTrack(track, mic);
    pc.ontrack = event => {
      if (peer !== pc) return;
      audio.srcObject = event.streams[0] || new MediaStream([event.track]);
      audio.muted = false;
      play();
      followVoice(event.track, pc).catch(() => {
        if (peer !== pc) return;
        if (hdActive) sendWsJson({type:'natural_avatar_stop'});
        stopVideo();
        status('Görüntü eşlenemedi. GPT-Live sesi açık.');
      });
    };
    pc.onconnectionstatechange = () => {
      if (peer !== pc) return;
      if (pc.connectionState === 'failed') failure('Ses bağlantısı kesildi. Tekrar deneyin.');
      if (pc.connectionState === 'disconnected') {
        clearTimeout(timer);
        status('Ses bağlantısı yenileniyor…');
        timer = setTimeout(() => failure('Bağlantı kesildi. Tekrar deneyin.'), 7000);
      }
      if (pc.connectionState === 'connected') {
        clearTimeout(timer);
        dom.raiseHandBtn.disabled = false;
        connectButton.hidden = true;
        muteButton.hidden = false;
        micStatus();
      }
    };
    // The server independently receives captions and controls the session.
    const channel = pc.createDataChannel('oai-events');
    channel.onmessage = ({data}) => {
      if (peer !== pc) return;
      const event = JSON.parse(data);
      if (event.type === 'error') failure('GPT-Live ses oturumunda bir sorun oluştu.');
    };
    timer = setTimeout(() => failure('Bağlantı zaman aşımına uğradı.'), 30000);
    status('GPT-Live bağlantısı kuruluyor…');
    await pc.setLocalDescription(await pc.createOffer());
    if (peer !== pc) return;
    if (!sendWsJson({type:'natural_offer', sdp:pc.localDescription.sdp, avatar:hdActive, greet:dom.lobbyAutoGreetToggle.checked})) {
      failure('Sunucu bağlantısı kesildi.');
    }
  } catch (error) {
    if (id === generation) failure(error.name === 'NotAllowedError'
      ? 'Mikrofon izni verilmedi. Tarayıcı izinlerini kontrol edin.'
      : 'Mikrofon açılamadı. HTTPS veya localhost üzerinden tekrar deneyin.');
  }
}

async function renewVideo(pc) {
  hdActive = false;
  budgetLabel.hidden = true;
  status('GPT-Live sesi açık. LiveAvatar görüntüsü yeniden bağlanıyor…');
  // The server closed the previous session before requesting this new one.
  await disconnectLiveAvatar(true, false);
  if (peer !== pc || state.finished || !state.isConnected) return;
  await connectLiveAvatar();
  if (peer !== pc || state.finished) return;
  if (!state.liveavatar.connected || !sendWsJson({
    type:'natural_avatar_resume', session_id:state.liveavatar.liveavatarSessionId,
  })) {
    stopVideo();
    status('LiveAvatar yeniden bağlanamadı. GPT-Live sesi ve yerel avatarla devam ediliyor.');
  }
}

function showBudget({credit_seconds:credit, session_seconds:session, sandbox}) {
  const clock = n => Math.floor(n / 60) + ':' + String(n % 60).padStart(2, '0');
  const balance = sandbox ? 'Sandbox · Kredi harcanmıyor' : credit == null
    ? 'Bakiye okunamadı' : 'Tahmini kredi süresi ' + clock(credit);
  const lines = [balance];
  if (session != null) lines.push('Görüntü oturumu ' + clock(session));
  const warning = credit != null && credit <= 10 ? 'Yerel avatara geçilecek'
    : session != null && session <= 10 ? 'Görüntü oturumu bitiyor' : '';
  if (warning) lines.push(warning);
  budgetLabel.toggleAttribute('data-warning', !!warning);
  budgetLabel.textContent = lines.join(' · ');
  budgetLabel.hidden = false;
}

export function onNaturalEvent(msg, append, hand) {
  if (state.finished) return;
  if (msg.type === 'natural_simli_token') {
    simli?.connect(msg.token);
  } else if (msg.type === 'natural_answer' && peer) {
    if (hdActive && !msg.avatar) stopVideo();
    const pc = peer;
    pc.setRemoteDescription({type:'answer', sdp:msg.sdp}).catch(() => {
      if (peer === pc) failure('Ses oturumu kurulamadı.');
    });
  } else if (msg.type === 'natural_avatar_budget' && peer && hdActive) {
    showBudget(msg);
  } else if (msg.type === 'natural_avatar_off' && peer) {
    if (msg.retry && hdActive && provider === 'liveavatar' && capture) {
      renewVideo(peer);
    } else {
      stopVideo(false);
      status(msg.detail);
    }
  } else if (msg.type === 'natural_avatar_ready' && peer && state.liveavatar.connected
             && msg.session_id === state.liveavatar.liveavatarSessionId) {
    hdActive = true;
    micStatus();
  } else if (msg.type === 'natural_error') {
    stopNatural(msg.detail);
  } else if (msg.type === 'natural_hand_down') {
    hand(false);
    dom.raiseHandBtn.disabled = !peer;
  } else if (msg.type === 'natural_affect_cue') {
    const toneMap = {
      integrity_warning: 'bg-red-950/95 text-red-200 border-red-500/60',
      integrity_terminate: 'bg-red-950/95 text-red-100 border-red-400/80',
      disengaged_terminate: 'bg-red-950/95 text-red-200 border-red-500/60',
      authority_reset: 'bg-amber-950/90 text-amber-200 border-amber-500/50',
      reality_check: 'bg-amber-950/90 text-amber-200 border-amber-500/50',
      probe_pressure: 'bg-rose-950/90 text-rose-200 border-rose-500/40',
      pivot_with_note: 'bg-slate-900 text-slate-200 border-slate-600/60',
      escalate_depth: 'bg-emerald-950/90 text-emerald-200 border-emerald-500/40',
    };
    if (dom.directorMoveBadge) {
      dom.directorMoveBadge.textContent = msg.label_tr || 'Canlı Yönlendirme';
      dom.directorMoveBadge.className = `text-[10px] px-2 py-0.5 rounded-full border font-semibold ${toneMap[msg.mode] || toneMap.probe_pressure}`;
    }
    if (dom.directorRationaleText) {
      dom.directorRationaleText.textContent = msg.reason_tr || '';
    }
    if (msg.mode === 'integrity_warning' || msg.mode === 'integrity_terminate') {
      showToast(msg.label_tr + ': ' + (msg.reason_tr || ''), 'error', 6000);
    }
    logTelemetry('AFFECT_CUE', msg.mode || 'cue', `${msg.label_tr || ''} · ${msg.reason_tr || ''}`);
  } else if (msg.type === 'natural_vision_update') {
    if (dom.drawerAffectStatus) {
      dom.drawerAffectStatus.textContent = 'OpenAI Vision + MediaPipe Aktif';
    }
    if (msg.visual_observation_tr && dom.facialMetricsLine) {
      const st = Number(msg.visual_stress_score) || 0;
      dom.facialMetricsLine.textContent = `Vision Stres ${st} • ${msg.visual_observation_tr}`;
    }
    if (msg.phone_or_external_screen || (Number(msg.people_count) || 1) > 1) {
      if (dom.facialEmotionBadge) {
        dom.facialEmotionBadge.textContent = (Number(msg.people_count) || 1) > 1
          ? `⚠️ ${msg.people_count} Kişi Görüldü`
          : '⚠️ Harici Cihaz / Telefon';
        dom.facialEmotionBadge.className = 'text-[10px] px-2 py-0.5 rounded-full border font-semibold backdrop-blur bg-red-950/95 border-red-500/70 text-red-200';
      }
    }
    logTelemetry('VISION', msg.body_language_state || 'ok', `stress=${msg.visual_stress_score} · ${msg.visual_observation_tr || ''}`);
  } else if (msg.type === 'natural_caption') {
    const candidate = msg.role === 'candidate';
    if (candidate && msg.start) simli?.send('SKIP');
    if (msg.start || !captions[msg.role]) {
      const card = append({role:msg.role, title:candidate ? 'Aday' : 'Mülakatçı', text:'', badge:'Canlı'});
      captions[msg.role] = card.querySelector('p');
    }
    const caption = captions[msg.role];
    caption.append(document.createTextNode(msg.delta));
    dom.dialogueStreamContainer.scrollTop = dom.dialogueStreamContainer.scrollHeight;
    dom.candidateInterimTranscript.textContent = candidate ? caption.textContent : '';
    dom.interviewerStateSubtext.textContent = candidate ? 'Dinliyorum…' : 'GPT-Live · Konuşuyor';
    if (!candidate) el('liveSpokenSubtitle').textContent = caption.textContent;
    dom.turnCountBadge.textContent = String(state.turnCount = msg.turn_count);
  }
}

connectButton.addEventListener('click', start);
dom.toggleCameraBtn.addEventListener('click', () => {
  if (state.natural && stream && !state.finished) void preview.toggle();
});
muteButton.addEventListener('click', () => {
  const track = stream?.getAudioTracks()[0];
  if (track) {
    track.enabled = !track.enabled;
    micStatus();
  }
});
playButton.addEventListener('click', play);
window.addEventListener('pagehide', () => { if (state.natural) stopNatural(); });
