// Batch samples on the browser audio thread, independently of rendering and inference.
class LocalPcm extends AudioWorkletProcessor {
  constructor() {
    super()
    this.size = Math.round(sampleRate / 4)
    this.buffer = new Int16Array(this.size)
    this.n = 0
    this.paused = true
    this.peak = 0
    this.port.onmessage = (e) => {
      this.paused = e.data !== 'record'
      if (this.paused) {
        this.flush()
        this.port.postMessage({ drained: true })
      }
    }
  }
  flush() {
    if (!this.n) return
    const frames = this.buffer.slice(0, this.n)
    this.port.postMessage({ pcm: frames.buffer, peak: this.peak }, [frames.buffer])
    this.n = 0
    this.peak = 0
  }
  process(inputs) {
    const channel = inputs[0]?.[0]
    if (!channel || this.paused) return true
    for (const sample of channel) {
      this.peak = Math.max(this.peak, Math.abs(sample))
      this.buffer[this.n++] = Math.max(-32768, Math.min(32767, Math.round(sample * 32768)))
      if (this.n === this.size) this.flush()
    }
    return true
  }
}
registerProcessor('local-pcm', LocalPcm)
