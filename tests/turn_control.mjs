import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import vm from 'node:vm';
import {SpeechTurn} from '../frontend/js/turn_control.js';
for (const tail of ['bitti.', 'çünkü...', 'AMA', 'yani,', 've', 'şöyle ki…', 'because']) {
  const turn = new SpeechTurn();
  turn.voice(100);
  turn.receive('Bir örnek ' + tail, true, 450);
  assert.equal(turn.ready(499), false);
  assert.equal(turn.ready(500), true);
}
const t = new SpeechTurn();
t.receive('Çünkü...', true, 100);
t.voice(480);
t.receive('Hızlıydı.', true, 650);
assert.equal(t.ready(879), false);
assert.equal(t.ready(880), true);
assert.equal(t.preview, 'Çünkü... Hızlıydı.');
assert.equal(t.long(80099), false);
assert.equal(t.long(80100), true);
t.reset();
assert.equal(t.preview, '');
assert.equal(t.long(90000), false);

t.receive('Birinci', true, 100);
t.receive('ikinci', true, 990);
assert.equal(t.ready(1300), false);
assert.equal(t.ready(1390), true);

t.reset();
t.receive('Ödeme sorgularını hızlandırdım', false, 100);
assert.equal(t.nextDraft(250), undefined);
assert.equal(t.nextDraft(260), t.preview);
assert.equal(t.nextDraft(261), undefined);
t.voice(360);
t.receive('Ödeme sorgularını hızlandırdık', false, 390);
assert.equal(t.nextDraft(390), '');
assert.equal(t.nextDraft(610), undefined);
assert.equal(t.ready(1039), false);
assert.equal(t.ready(1040), true);
t.receive('Ödeme sorgularını hızlandırdık', true, 1050);
assert.equal(t.ready(1050), true);
assert.equal(t.nextDraft(1050), t.preview);
t.reset();
assert.equal(t.nextDraft(1100), undefined);
assert.equal(t.ready(1600), false);

// Drive the real recognition callbacks without a microphone or a network connection.
let now = 0, tick, onset = false;
const sent = [];
const noop = () => {};
const env = {
  SpeechTurn, clearTimeout, setTimeout, AbortController,
  performance: {now: () => now},
  requestAnimationFrame: fn => { tick = fn; },
  createCalibration: () => () => 0.01,
  appendDialogueMessage: noop,
  sendWsJson: event => { sent.push(event); return true; },
  state: {
    floorOpen:true, isConnected:true, isMicEnabled:true, floorTurn:'turn-4',
    mediaStream:{getAudioTracks: () => []},
    mediaRecorder:{state:'inactive'}, utteranceAudioBlobs:[{}],
  },
  dom: {
    candidateStageCard:{classList:{toggle:noop}}, micLevelBar:{style:{}},
    micLevelText:{}, sttLiveBadge:{}, candidateInterimTranscript:{}, longAnswerHint:{}, candidateNameInput:{},
  },
  window: {AudioContext:class {
    sampleRate = 48000;
    createMediaStreamSource(){return {connect:noop};}
    createAnalyser(){return {
      frequencyBinCount:256,
      getFloatTimeDomainData: samples => samples.fill(onset ? 0.1 : 0),
      getByteFrequencyData: bins => { bins[8] = 100; },
    };}
  }},
};
const vad = readFileSync(new URL('../frontend/js/vad_stt.js',import.meta.url),'utf8');
vm.runInNewContext(vad.replace(/^import .*;$/gm, '').replaceAll('export ',''), env);
env.setupWebAudioVadAnalyser(env.state.mediaStream);
env.acceptSpeech('İndeksi ekledik ama', false);
now = 180; tick();
assert.equal(sent[0].type, 'speech_preview');
assert.equal(sent[0].turn_id, 'turn-4');
now = 200; env.acceptSpeech('İndeksi ekledik ama', true);
now = 350; env.acceptSpeech('sonucu ölçmedik.', true); tick();
assert.equal(sent[1].transcript, '');
now = 380; tick();
assert.equal(sent[2].type, 'speech_preview');
now = 749; tick();
assert.equal(sent.length, 3);
onset = true;
now = 750; tick();
assert.equal(sent.length, 3);
onset = false;
now = 766; tick();
assert.equal(sent[3].type, 'audio_chunk');
assert.equal(sent[3].transcript, 'İndeksi ekledik ama sonucu ölçmedik.');
env.state.floorOpen = false;
env.suspendSpeech();
env.acceptSpeech('Yankı', true);
now = 2000; tick();
assert.equal(sent.length, 4);
