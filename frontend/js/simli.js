// Simli receives only the interviewer's 16 kHz PCM. GPT-Live remains the audio player.
export class SimliVideo {
  constructor(video, onDrop) {
    this.video = video;
    this.onDrop = onDrop;
    this.closed = false;
    this.ready = new Promise(resolve => { this.resolve = resolve; });
    this.timeout = setTimeout(() => this.close(), 22000);
  }

  connect(token) {
    if (this.closed || this.ws) return;
    const LK = window.LivekitClient;
    if (!token || !LK?.Room) return this.close();
    try {
      const url = new URL('wss://api.simli.ai/compose/webrtc/livekit');
      url.searchParams.set('session_token', token);
      const ws = this.ws = new WebSocket(url);
      const room = this.room = new LK.Room({adaptiveStream:false});
      room.on(LK.RoomEvent.TrackSubscribed, track => {
        if (this.closed || track.kind !== LK.Track.Kind.Video) return;
        this.video.muted = true;
        track.attach(this.video);
        this.track = track;
        this.checkReady();
      });
      room.on(LK.RoomEvent.TrackUnsubscribed, track => {
        if (track === this.track) this.close();
      });
      room.on(LK.RoomEvent.Disconnected, () => this.close());
      ws.onclose = ws.onerror = () => this.close();
      ws.onmessage = async ({data}) => {
        if (this.closed || typeof data !== 'string') return;
        if (data === 'START') {
          this.started = true;
          this.checkReady();
        } else if (/^(ERROR|RATE LIMIT|STOP|CLIENT NOT CONNECTED|CLOSING REASON|ENDFRAME)/.test(data)) {
          this.close();
        } else if (data.startsWith('{')) {
          try {
            const info = JSON.parse(data);
            if (info.livekit_url && info.livekit_token) {
              await room.connect(info.livekit_url, info.livekit_token);
              if (this.closed) await room.disconnect();
            }
          } catch { this.close(); }
        }
      };
    } catch { this.close(); }
  }

  checkReady() {
    if (this.started && this.track && !this.closed) {
      clearTimeout(this.timeout);
      this.active = true;
      this.resolve(true);
    }
  }

  send(data) {
    if (!this.active || this.closed) return;
    // Avoid playing a long backlog of stale mouth movements on a slow link.
    if (this.ws.readyState !== WebSocket.OPEN || this.ws.bufferedAmount > 32000) return this.close();
    try { this.ws.send(data); } catch { this.close(); }
  }

  close() {
    if (this.closed) return;
    this.closed = true;
    clearTimeout(this.timeout);
    this.resolve(false);
    this.ws?.close();
    this.track?.detach(this.video);
    this.room?.disconnect();
    this.video.srcObject = null;
    if (this.active) this.onDrop();
  }
}
