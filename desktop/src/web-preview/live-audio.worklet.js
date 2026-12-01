// Audio thread, mono PCM at 16 kHz. Split at a pause when possible.
class LivePcm extends AudioWorkletProcessor {
  constructor() {
    super();
    this.samples = new Int16Array(160000);
    this.used = 0;
    this.quiet = 0;
    this.active = false;
    this.port.onmessage = ({ data }) => {
      if (data === "start") this.active = true;
      if (data === "pause") this.active = false;
      if (data === "finish") {
        this.active = false;
        this.flush();
        this.port.postMessage("finished");
      }
    };
  }
  flush() {
    if (!this.used) return;
    const pcm = this.samples.slice(0, this.used);
    this.port.postMessage(pcm.buffer, [pcm.buffer]);
    this.used = 0;
    this.quiet = 0;
  }
  process(inputs) {
    const channel = inputs[0]?.[0];
    if (!this.active || !channel) return true;
    for (const sample of channel) {
      this.samples[this.used++] = Math.round(Math.max(-1, Math.min(1, sample)) * 32767);
      this.quiet = Math.abs(sample) < 0.012 ? this.quiet + 1 : 0;
      if (this.used === this.samples.length || (this.used >= 64000 && this.quiet >= 4000)) this.flush();
    }
    return true;
  }
}
registerProcessor("fahmm-live-pcm", LivePcm);
