import { API_BASE, state, dom } from './state.js';
import { sendWsJson } from './ws.js';

const el = id => document.getElementById(id);
const mode = el('conversationMode');
const controls = el('naturalControls');
const audio = el('naturalAudio');
const connectButton = el('naturalConnect');
const muteButton = el('naturalMute');
const playButton = el('naturalPlay');
let peer, stream, timer, caption;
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
    status.textContent = health.features?.natural_interview
      ? 'API kullanımı ücretlidir. Bağlantı odada başlar.'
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
  document.documentElement.classList.toggle('natural-room', enabled);
  controls.hidden = !enabled;
  caption = null;
  if (enabled) {
    dom.activeVoiceBadge.textContent = 'GPT-Live · ' + voice;
    dom.activeVoiceBadge.title = 'OpenAI GPT-Live 1.2';
    el('liveSpokenSubtitle').textContent = 'Mülakatçının sözleri burada görünecek.';
    stopNatural();
  }
}

function micStatus() {
  const enabled = stream?.getAudioTracks()[0]?.enabled;
  muteButton.textContent = enabled ? 'Mikrofonu kapat' : 'Mikrofonu aç';
  dom.candidateMicDot.style.backgroundColor = enabled ? '#39d98a' : '';
  status(enabled ? 'Dinliyorum. Dilediğiniz zaman konuşabilirsiniz.' : 'Mikrofon kapalı.');
}

export function stopNatural(detail = '') {
  generation++;
  clearTimeout(timer);
  const prev = peer;
  peer = null;
  prev?.close();
  stream?.getTracks().forEach(track => track.stop());
  stream = null;
  audio.srcObject = null;
  caption = null;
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
    await audio.play();
    if (id === generation) playButton.hidden = true;
  } catch {
    if (id === generation) playButton.hidden = false;
  }
}

async function start() {
  if (!state.natural || state.finished || !state.isConnected || peer || connectButton.disabled) return;
  const id = ++generation;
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
    const pc = peer = new RTCPeerConnection();
    const track = mic.getAudioTracks()[0];
    track.onended = () => { if (peer === pc) failure('Mikrofon bağlantısı kesildi.'); };
    pc.addTrack(track, mic);
    pc.ontrack = event => {
      if (peer !== pc) return;
      audio.srcObject = event.streams[0] || new MediaStream([event.track]);
      play();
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
    if (!sendWsJson({type:'natural_offer', sdp:pc.localDescription.sdp, greet:dom.lobbyAutoGreetToggle.checked})) {
      failure('Sunucu bağlantısı kesildi.');
    }
  } catch (error) {
    if (id === generation) failure(error.name === 'NotAllowedError'
      ? 'Mikrofon izni verilmedi. Tarayıcı izinlerini kontrol edin.'
      : 'Mikrofon açılamadı. HTTPS veya localhost üzerinden tekrar deneyin.');
  }
}

export function onNaturalEvent(msg, append, hand) {
  if (state.finished) return;
  if (msg.type === 'natural_answer' && peer) {
    const pc = peer;
    pc.setRemoteDescription({type:'answer', sdp:msg.sdp}).catch(() => {
      if (peer === pc) failure('Ses oturumu kurulamadı.');
    });
  } else if (msg.type === 'natural_error') {
    stopNatural(msg.detail);
  } else if (msg.type === 'natural_hand_down') {
    hand(false);
    dom.raiseHandBtn.disabled = !peer;
  } else if (msg.type === 'natural_caption') {
    const candidate = msg.role === 'candidate';
    if (msg.start || !caption) {
      const card = append({role:msg.role, title:candidate ? 'Aday' : 'Mülakatçı', text:'', badge:'Canlı'});
      caption = card.querySelector('p');
    }
    caption.append(document.createTextNode(msg.delta));
    dom.dialogueStreamContainer.scrollTop = dom.dialogueStreamContainer.scrollHeight;
    dom.candidateInterimTranscript.textContent = candidate ? caption.textContent : '';
    dom.interviewerStateSubtext.textContent = candidate ? 'Dinliyorum…' : 'GPT-Live · Konuşuyor';
    if (!candidate) el('liveSpokenSubtitle').textContent = caption.textContent;
    dom.turnCountBadge.textContent = String(state.turnCount = msg.turn_count);
  }
}

connectButton.addEventListener('click', start);
muteButton.addEventListener('click', () => {
  const track = stream?.getAudioTracks()[0];
  if (track) {
    track.enabled = !track.enabled;
    micStatus();
  }
});
playButton.addEventListener('click', play);
window.addEventListener('pagehide', () => { if (state.natural) stopNatural(); });
