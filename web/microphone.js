class VoiceFrames extends AudioWorkletProcessor {
  constructor() {
    super();
    this.frame = new Int16Array(640);
    this.used = 0;
    this.above = 0;
    this.silent = 20;
  }
  process(inputs) {
    const raw = inputs[0]?.[0];
    if (!raw) return true;
    for (const x of raw) {
      this.frame[this.used++] = Math.max(
        -32768,
        Math.min(32767, Math.round(x * 32767)),
      );
      if (this.used !== this.frame.length) continue;
      const rms = Math.sqrt(
        this.frame.reduce((s, v) => s + (v / 32768) ** 2, 0) / this.used,
      );
      if (rms > 0.025) {
        this.above++;
        if (this.above === 2 && this.silent >= 5)
          this.port.postMessage("speech");
        if (this.above >= 2) this.silent = 0;
      } else {
        this.silent++;
        this.above = 0;
        if (this.silent === 5) this.port.postMessage("pause");
      }
      this.port.postMessage(this.frame.buffer, [this.frame.buffer]);
      this.frame = new Int16Array(640);
      this.used = 0;
    }
    return true;
  }
}
registerProcessor("voice-frames", VoiceFrames);
