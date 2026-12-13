class PcmCapture extends AudioWorkletProcessor {
  constructor() {
    super();
    this.ratio = sampleRate / 16000;
    this.pos = 0;
    this.prev = 0;
    this.chunk = new Int16Array(640);
    this.filled = 0;
    this.blocks = 0;
    this.energy = 0;
    this.count = 0;
  }

  push(sample) {
    const clamped = Math.max(-1, Math.min(1, sample));
    this.chunk[this.filled++] = clamped < 0 ? clamped * 32768 : clamped * 32767;
    if (this.filled === this.chunk.length) {
      this.port.postMessage({ type: "pcm", buffer: this.chunk.buffer }, [this.chunk.buffer]);
      this.chunk = new Int16Array(640);
      this.filled = 0;
    }
  }

  process(inputs) {
    const channel = inputs[0] && inputs[0][0];
    if (!channel || channel.length === 0) return true;
    const n = channel.length;

    for (let i = 0; i < n; i++) this.energy += channel[i] * channel[i];
    this.count += n;
    this.blocks += 1;
    if (this.blocks % 8 === 0) {
      this.port.postMessage({ type: "level", value: Math.sqrt(this.energy / this.count) });
      this.energy = 0;
      this.count = 0;
    }

    if (this.ratio === 1) {
      for (let i = 0; i < n; i++) this.push(channel[i]);
      return true;
    }

    let pos = this.pos;
    while (Math.floor(pos) + 1 <= n - 1) {
      const i0 = Math.floor(pos);
      const a = i0 < 0 ? this.prev : channel[i0];
      const b = channel[i0 + 1];
      this.push(a + (b - a) * (pos - i0));
      pos += this.ratio;
    }
    this.prev = channel[n - 1];
    this.pos = pos - n;
    return true;
  }
}

registerProcessor("pcm-capture", PcmCapture);
