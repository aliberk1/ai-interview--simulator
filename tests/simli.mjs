import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';

const src = await readFile(new URL('../frontend/js/simli.js', import.meta.url));
const {SimliVideo} = await import('data:text/javascript;base64,' + src.toString('base64'));
let ws, room;
globalThis.WebSocket = class {
  static OPEN = 1;
  constructor(url) {
    assert.equal(String(url), 'wss://api.simli.ai/compose/webrtc/livekit?session_token=temporary');
    this.readyState = 1;
    this.sent = [];
    ws = this;
  }
  send(message) { this.sent.push(message); }
  close() { this.readyState = 3; }
};
globalThis.window = {LivekitClient:{
  Track:{Kind:{Video:'video', Audio:'audio'}},
  RoomEvent:{TrackSubscribed:'sub', TrackUnsubscribed:'unsub', Disconnected:'disconnected'},
  Room:class {
    constructor() { room = this; }
    on(name, fn) { this[name] = fn; }
    async connect(url, token) {
      assert.equal(url, 'wss://test');
      assert.equal(token, 'room-token');
    }
    disconnect() { this.disconnected(); }
  },
}};
const video = {};
let dropped = 0;
const simli = new SimliVideo(video, () => dropped++);
simli.connect('temporary');
await ws.onmessage({data:JSON.stringify({livekit_url:'wss://test', livekit_token:'room-token'})});
room.sub({kind:'audio', attach(){assert.fail('Simli must never play audio');}});
room.sub({kind:'video', attach(el){el.srcObject = 'track';}, detach(el){el.srcObject = null;}});
assert.equal(video.muted, true);
simli.send('too early');
assert.deepEqual(ws.sent, []);
await ws.onmessage({data:'START'});
assert.equal(await simli.ready, true);
assert.equal(video.srcObject, 'track');
const audio = new ArrayBuffer(2048);
simli.send(audio);
simli.send('SKIP');
assert.deepEqual(ws.sent, [audio, 'SKIP']);
await ws.onmessage({data:'STOP'});
ws.onclose();
simli.send(audio);
assert.equal(ws.sent.length, 2);
assert.equal(dropped, 1);
assert.equal(ws.readyState, 3);
assert.equal(video.srcObject, null);

const failed = new SimliVideo(video, () => assert.fail('Never started'));
failed.connect('temporary');
await ws.onmessage({data:'ERROR: SESSION_TOKEN_EXPIRED'});
assert.equal(await failed.ready, false);
assert.equal(ws.readyState, 3);
console.log('Simli video, single audio source, interruption and fallback passed');
