// Áudio do PWA: toca o PCM que o servidor manda (voz, música, alarme) e captura o microfone.

const START_LEAD_S = 0.12; // folga ao (re)começar uma fila, para não picotar

export class Player {
  constructor() {
    this.ctx = new AudioContext({ latencyHint: "interactive" });
    this.master = this.ctx.createGain();
    this.master.connect(this.ctx.destination);
    this.voice = this.ctx.createGain();
    this.voice.connect(this.master);
    this.music = this.ctx.createGain();
    this.music.connect(this.master);
    this.sources = new Set();
    this.nextTime = 0;
    this.rate = 24000;
    this.kind = "voice";
    this.odd = null; // byte que sobrou de um pacote ímpar
    this.drainTimers = new Map(); // timer -> callback de "terminou de tocar"
    this.confirm = null;
    fetch("/sounds/confirm.wav")
      .then((r) => r.arrayBuffer())
      .then((b) => this.ctx.decodeAudioData(b))
      .then((buf) => { this.confirm = buf; })
      .catch((e) => console.warn("confirm.wav:", e));
  }

  get sampleRate() { return this.ctx.sampleRate; }
  get running() { return this.ctx.state === "running"; }

  async resume() {
    if (this.ctx.state !== "running") await this.ctx.resume();
  }

  /** 0-100, em escala perceptiva (como o amixer -M do Pi). */
  setVolume(value) {
    const g = (value / 100) ** 2;
    this.master.gain.setTargetAtTime(g, this.ctx.currentTime, 0.03);
  }

  duck(value) {
    this.music.gain.setTargetAtTime(value, this.ctx.currentTime, 0.08);
  }

  start(sampleRate, kind) {
    this.rate = sampleRate;
    this.kind = kind || "voice";
    this.odd = null;
    if (this.kind !== "voice") this.music.gain.value = 1;
  }

  feed(arrayBuffer) {
    let bytes = new Uint8Array(arrayBuffer);
    if (this.odd !== null) {
      const joined = new Uint8Array(bytes.length + 1);
      joined[0] = this.odd;
      joined.set(bytes, 1);
      bytes = joined;
      this.odd = null;
    }
    if (bytes.length % 2) {
      this.odd = bytes[bytes.length - 1];
      bytes = bytes.subarray(0, bytes.length - 1);
    }
    const n = bytes.length / 2;
    if (!n) return;
    const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.length);
    const buf = this.ctx.createBuffer(1, n, this.rate);
    const out = buf.getChannelData(0);
    for (let i = 0; i < n; i++) out[i] = view.getInt16(i * 2, true) / 32768;
    const src = this.ctx.createBufferSource();
    src.buffer = buf;
    src.connect(this.kind === "voice" ? this.voice : this.music);
    const now = this.ctx.currentTime;
    if (this.nextTime < now) this.nextTime = now + START_LEAD_S;
    src.start(this.nextTime);
    this.nextTime += buf.duration;
    this.sources.add(src);
    src.onended = () => this.sources.delete(src);
  }

  playConfirm() {
    if (!this.confirm) return;
    const src = this.ctx.createBufferSource();
    src.buffer = this.confirm;
    src.connect(this.voice);
    src.start();
  }

  /** Para tudo que está tocando ou na fila (stop_audio). */
  stop() {
    for (const src of this.sources) {
      try { src.stop(); } catch { /* já parou */ }
    }
    this.sources.clear();
    this.nextTime = 0;
    this.odd = null;
    this.music.gain.cancelScheduledValues(this.ctx.currentTime);
    this.music.gain.value = 1;
    for (const [timer, cb] of this.drainTimers) {
      clearTimeout(timer);
      cb();
    }
    this.drainTimers.clear();
  }

  /** Chama cb quando a fila atual terminar de tocar (para o playback_done). */
  whenDrained(cb) {
    const left = this.running ? Math.max(0, this.nextTime - this.ctx.currentTime) : 0;
    const timer = setTimeout(() => {
      this.drainTimers.delete(timer);
      cb();
    }, left * 1000 + 50);
    this.drainTimers.set(timer, cb);
  }
}

export class Mic {
  /** onChunk(ArrayBuffer): PCM int16 mono na taxa do AudioContext. */
  constructor(ctx, onChunk) {
    this.ctx = ctx;
    this.onChunk = onChunk;
    this.stream = null;
    this.source = null;
    this.node = null;
    this.moduleLoaded = false;
  }

  get open() { return this.stream !== null; }

  async start() {
    if (this.stream) return;
    if (!navigator.mediaDevices?.getUserMedia) {
      throw new Error("Este navegador não dá acesso ao microfone aqui (precisa de HTTPS).");
    }
    const stream = await navigator.mediaDevices.getUserMedia({
      audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true },
    });
    if (!this.moduleLoaded) {
      await this.ctx.audioWorklet.addModule("/mic-worklet.js");
      this.moduleLoaded = true;
    }
    this.stream = stream;
    this.source = this.ctx.createMediaStreamSource(stream);
    this.node = new AudioWorkletNode(this.ctx, "mic-capture", {
      numberOfInputs: 1,
      numberOfOutputs: 0,
      processorOptions: { chunk: Math.round(this.ctx.sampleRate * 0.04) },
    });
    this.node.port.onmessage = (e) => this.onChunk(e.data);
    this.source.connect(this.node);
  }

  stop() {
    if (!this.stream) return;
    this.stream.getTracks().forEach((t) => t.stop());
    this.source.disconnect();
    this.node.port.onmessage = null;
    this.stream = this.source = this.node = null;
  }
}
