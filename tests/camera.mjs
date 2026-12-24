import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';

const src = await readFile(new URL('../frontend/js/camera.js', import.meta.url));
const {createCameraPreview} = await import('data:text/javascript;base64,' + src.toString('base64'));

const state = {techCheckCameraId:'preferred'};
const video = {play:async () => {}, srcObject:null};
const button = {};
let hidden;
const overlay = {classList:{toggle(key, value) {
  assert.equal(key, 'hidden');
  hidden = value;
}}};
const warnings = [];
const changes = [];
const preview = createCameraPreview(state, {
  candidateVideo:video, toggleCameraBtn:button, cameraPlaceholderOverlay:overlay,
}, msg => warnings.push(msg), (active, el) => {
  assert.equal(el, video);
  changes.push(active);
});
const mediaDevices = {};
Object.defineProperty(globalThis, 'navigator', {value:{mediaDevices}, configurable:true});

function fakeCamera() {
  const track = {readyState:'live', stop(){this.readyState='ended';}};
  return {track, getVideoTracks:()=>[track], getTracks:()=>[track]};
}

const first = fakeCamera();
mediaDevices.getUserMedia = async options => {
  assert.equal(options.audio, false);
  assert.equal(options.video.deviceId.ideal, 'preferred');
  return first;
};
await preview.toggle();
assert.equal(video.srcObject, first);
assert.equal(video.muted, true);
assert.equal(hidden, true);
assert.equal(state.isCameraEnabled, true);
assert.deepEqual(changes, [true]);
await preview.toggle();
assert.equal(first.track.readyState, 'ended');
assert.equal(video.srcObject, null);
assert.equal(hidden, false);
assert.deepEqual(changes, [true, false]);

mediaDevices.getUserMedia = async () => {throw new DOMException('Denied', 'NotAllowedError');};
await preview.toggle();
assert.equal(warnings.length, 1);
assert.equal(state.isCameraEnabled, false);
assert.equal(button.textContent, 'Kamerayı aç');
assert.deepEqual(changes, [true, false]);

const late = fakeCamera();
let grant;
mediaDevices.getUserMedia = () => new Promise(resolve => {grant = resolve;});
const pending = preview.toggle();
preview.stop();
const next = fakeCamera();
mediaDevices.getUserMedia = async () => next;
await preview.toggle();
grant(late);
await pending;
assert.equal(late.track.readyState, 'ended');
assert.equal(video.srcObject, next);
assert.deepEqual(changes, [true, false, true]);
next.track.onended();
assert.equal(video.srcObject, null);
assert.equal(state.isCameraEnabled, false);
assert.equal(warnings.length, 2);
assert.deepEqual(changes, [true, false, true, false]);
console.log('Camera preview, affect lifecycle, denial, release, late grant and device loss passed');
