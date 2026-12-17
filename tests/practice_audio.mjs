import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
const src = await readFile(new URL('../frontend/js/practice_audio.js', import.meta.url));
const {setupPracticeAudio} = await import('data:text/javascript;base64,'+src.toString('base64'));
const nodes = new Map();
const form = {querySelector(key) {
  if (!nodes.has(key)) nodes.set(key, {load(){}, removeAttribute(){delete this.src;}});
  return nodes.get(key);
}};
let stopped = 0, requested = 0;
const stream = {getTracks:()=>[{stop(){stopped++;}}]};
Object.defineProperty(globalThis,'navigator',{value:{mediaDevices:{getUserMedia:async()=>{requested++;return stream;}}}});
globalThis.MediaRecorder = class {
  start(){this.state='recording';}
  stop(){this.state='inactive';this.ondataavailable({data:new Blob(['clip'])});this.onstop();}
};
const dispose = setupPracticeAudio(form,()=>{});
const button = nodes.get('[data-record]');
assert.equal(requested,0);
await button.onclick();
await button.onclick();
const audio = nodes.get('audio');
assert.ok(stopped && audio.src);
const clip = audio.src;
nodes.get('[data-erase]').onclick();
assert.equal(audio.src,undefined);
await assert.rejects(fetch(clip));
const pending = button.onclick();
dispose();
const prev = stopped;
await pending;
assert.ok(stopped>prev);
navigator.mediaDevices.getUserMedia=async()=>{throw Error('denied');};
await button.onclick();
assert.match(nodes.get('[data-status]').textContent,/Yazarak/);
console.log('Practice permission, stop, deletion, late grant and denial passed');
