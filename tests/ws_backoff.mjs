import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import vm from 'node:vm';

const file = readFileSync(new URL('../frontend/js/ws.js',import.meta.url),'utf8');
let scheduled;
const noop = () => {};
const env = {
  WS_BASE:'ws://test', floor:noop, hand:noop, state:{liveavatar:{}}, dom:{wsStatusText:{}},
  WebSocket:class {close(){}}, updateWsBadge:noop, setInterviewerSpeakingState:noop,
  stopAllInterviewerAudioImmediately:noop, handleServerWebSocketMessage:noop,
  syncVoiceConfigToServer:noop, startInterviewTimer:noop, fetchAdaptiveProgress:noop, showToast:noop,
  clearTimeout:()=>{scheduled=null;},setTimeout:(fn,delay)=>{scheduled={fn,delay};return scheduled;}
};
vm.runInNewContext(file.slice(file.indexOf('let cancelConnection'),file.indexOf('export function updateWsBadge')).replaceAll('export ',''),env);
const connected=env.connectWebSocket('session');
for (const delay of [1,2,4,8,8]) {
  env.state.ws.onclose({code:1006});
  assert.equal(scheduled.delay,delay*1000);
  scheduled.fn();
}
env.state.ws.onmessage({data:JSON.stringify({type:'session_connected'})});
assert.equal(await connected,true);
env.state.ws.onclose({code:1006});
assert.equal(scheduled.delay,1000);
env.closeInterviewSocket();
assert.equal(scheduled,null);
