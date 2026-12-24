// Mono signed 16-bit little-endian audio, batched off the UI thread.
class InterviewPcmCapture extends AudioWorkletProcessor {
  constructor(options) {
    super();
    this.frameBytes = options?.processorOptions?.frameBytes || 8192;
    this.frame = new DataView(new ArrayBuffer(this.frameBytes));
    this.offset = 0;
  }
  process(inputs) {
    for (const sample of inputs[0]?.[0] || []) {
      this.frame.setInt16(this.offset, Math.max(-32768, Math.min(32767, sample * 32768)), true);
      this.offset += 2;
      if (this.offset === this.frame.byteLength) {
        this.port.postMessage(this.frame.buffer, [this.frame.buffer]);
        this.frame = new DataView(new ArrayBuffer(this.frameBytes));
        this.offset = 0;
      }
    }
    return true;
  }
}
registerProcessor('interview-pcm', InterviewPcmCapture);
