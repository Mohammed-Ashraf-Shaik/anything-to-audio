/**
 * SonicAM Audio Visualizer Engine
 * Web Audio API Oscilloscope, Spectrum Bars & Acoustic Scan Visualizer
 */

class SonicVisualizer {
  constructor(canvasId) {
    this.canvas = document.getElementById(canvasId);
    if (!this.canvas) return;
    this.ctx = this.canvas.getContext('2d');

    this.audioCtx = null;
    this.analyser = null;
    this.micAnalyser = null;
    this.micSourceNode = null;
    this.dataArray = null;
    this.bufferLength = 0;

    this.mode = 'idle'; // 'idle', 'analyzing', 'mic', 'playback', 'playback-sim'
    this.animationId = null;
    this.phase = 0;
    this.displayWidth = 900;
    this.displayHeight = 110;

    this.resizeCanvas();
    window.addEventListener('resize', () => this.resizeCanvas());
    if (typeof ResizeObserver !== 'undefined') {
      this._resizeObserver = new ResizeObserver(() => this.resizeCanvas());
      this._resizeObserver.observe(this.canvas);
    }
    this.reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)');
    this.startLoop();
  }

  resizeCanvas() {
    if (!this.canvas || !this.ctx) return;
    const rect = this.canvas.getBoundingClientRect();
    if (!rect.width || !rect.height) return;
    const dpr = Math.min(window.devicePixelRatio || 1, 2.5);
    this.canvas.width = Math.round(rect.width * dpr);
    this.canvas.height = Math.round(rect.height * dpr);
    this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    this.displayWidth = rect.width;
    this.displayHeight = rect.height;
  }

  initAudioContext() {
    if (!this.audioCtx) {
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      if (!AudioCtx) return;
      this.audioCtx = new AudioCtx();
    }
    if (this.audioCtx.state === 'suspended') {
      this.audioCtx.resume().catch(() => {});
    }
  }

  connectStream(stream) {
    try {
      this.initAudioContext();
      if (!this.audioCtx) {
        this.setMode('analyzing');
        return;
      }
      if (this.micSourceNode) {
        try { this.micSourceNode.disconnect(); } catch (_) {}
      }

      // Dedicated analyser for microphone that is NEVER connected to audioCtx.destination (prevents feedback)
      if (!this.micAnalyser) {
        this.micAnalyser = this.audioCtx.createAnalyser();
        this.micAnalyser.fftSize = 128;
        this.micAnalyser.smoothingTimeConstant = 0.84;
      }

      this.micSourceNode = this.audioCtx.createMediaStreamSource(stream);
      this.micSourceNode.connect(this.micAnalyser);

      this.analyser = this.micAnalyser;
      this.bufferLength = this.micAnalyser.frequencyBinCount;
      this.dataArray = new Uint8Array(this.bufferLength);
      this.setMode('mic');
    } catch (e) {
      console.warn('Could not connect audio stream to visualizer:', e);
      this.setMode('analyzing');
    }
  }

  disconnectStream() {
    if (this.micSourceNode) {
      try { this.micSourceNode.disconnect(); } catch (_) {}
      this.micSourceNode = null;
    }
    if (this.mode === 'mic') {
      this.setMode('idle');
    }
  }

  connectAudioElement(audioEl) {
    // Do not attach createMediaElementSource on cross-origin Apple CDN preview streams
    // because CORS policies can silence cross-origin audio nodes. Playback events drive mode transitions.
    if (!audioEl || audioEl.dataset.visBound) return;
    audioEl.dataset.visBound = '1';
    audioEl.addEventListener('play', () => this.setMode('playback-sim'));
    audioEl.addEventListener('pause', () => {
      if (this.mode === 'playback-sim' || this.mode === 'playback') {
        this.setMode('idle');
      }
    });
    audioEl.addEventListener('ended', () => {
      if (this.mode === 'playback-sim' || this.mode === 'playback') {
        this.setMode('idle');
      }
    });
  }

  setMode(mode) {
    this.mode = mode;
    const statusLabel = document.getElementById('visualizerStatus');
    if (!statusLabel) return;

    const mobile = window.SONICAM_IS_MOBILE_APP;
    statusLabel.parentElement.classList.toggle('hidden', Boolean(mobile && mode === 'idle'));
    switch (mode) {
      case 'mic':
        statusLabel.textContent = mobile ? 'LISTENING' : 'LIVE MIC SPECTRUM (ACTIVE)';
        statusLabel.style.color = 'var(--neon-cyan)';
        break;
      case 'analyzing':
        statusLabel.textContent = mobile ? 'SEARCHING' : 'ANALYZING ACOUSTIC LANDMARKS';
        statusLabel.style.color = '#fbbf24';
        break;
      case 'playback':
      case 'playback-sim':
        statusLabel.textContent = mobile ? 'PREVIEW' : 'PREVIEW AUDIO SPECTRUM';
        statusLabel.style.color = '#f59e0b';
        break;
      default:
        statusLabel.textContent = mobile ? '' : 'IDLE SPECTRUM';
        statusLabel.style.color = 'var(--text-muted)';
    }
  }

  startLoop() {
    let lastUpdate = -Infinity;
    const render = (now = 0) => {
      const delay = this.reduceMotion.matches ? 500 : this.mode === 'idle' ? 65 : 30;
      if (!document.hidden && now - lastUpdate >= delay) {
        this.draw();
        lastUpdate = now;
      }
      this.animationId = requestAnimationFrame(render);
    };
    render();
  }

  _drawRoundedTopBar(x, y, width, height, radius) {
    const { ctx } = this;
    const r = Math.min(radius, width / 2, height / 2);
    if (typeof ctx.roundRect === 'function') {
      ctx.beginPath();
      ctx.roundRect(x, y, width, height, [r, r, 0, 0]);
      ctx.fill();
      return;
    }
    ctx.beginPath();
    ctx.moveTo(x, y + height);
    ctx.lineTo(x, y + r);
    ctx.quadraticCurveTo(x, y, x + r, y);
    ctx.lineTo(x + width - r, y);
    ctx.quadraticCurveTo(x + width, y, x + width, y + r);
    ctx.lineTo(x + width, y + height);
    ctx.closePath();
    ctx.fill();
  }

  draw() {
    const { ctx, displayWidth, displayHeight } = this;
    if (!ctx || !displayWidth || !displayHeight) return;

    ctx.clearRect(0, 0, displayWidth, displayHeight);

    if (this.mode === 'mic' && this.analyser && this.dataArray) {
      this.analyser.getByteFrequencyData(this.dataArray);
      this.drawFrequencyBars(this.dataArray, false);
    } else if (this.mode === 'playback' && this.analyser && this.dataArray) {
      this.analyser.getByteFrequencyData(this.dataArray);
      this.drawFrequencyBars(this.dataArray, true);
    } else if (this.mode === 'analyzing') {
      this.drawAnalyzingSweep();
    } else if (this.mode === 'playback-sim') {
      this.drawSimulatedBeats();
    } else {
      this.drawAmbientWaves();
    }
  }

  drawWebWaves() {
    const { ctx, displayWidth, displayHeight } = this;
    if (!this.reduceMotion.matches) this.phase += 0.025;

    const centerY = displayHeight / 2;
    for (let w = 0; w < 2; w++) {
      ctx.beginPath();
      ctx.lineWidth = w === 0 ? 2 : 1.4;

      const grad = ctx.createLinearGradient(0, 0, displayWidth, 0);
      if (w === 0) {
        grad.addColorStop(0, 'rgba(229, 169, 80, 0.14)');
        grad.addColorStop(0.5, 'rgba(245, 158, 11, 0.72)');
        grad.addColorStop(1, 'rgba(140, 74, 34, 0.2)');
      } else {
        grad.addColorStop(0, 'rgba(140, 74, 34, 0.15)');
        grad.addColorStop(0.5, 'rgba(194, 65, 12, 0.45)');
        grad.addColorStop(1, 'rgba(229, 169, 80, 0.22)');
      }
      ctx.strokeStyle = grad;

      for (let x = 0; x <= displayWidth; x += 4) {
        const freq = 0.008 + w * 0.004;
        const speed = this.phase * (w === 0 ? 1 : -0.8);
        const env = Math.sin((x / displayWidth) * Math.PI);
        const y = centerY + Math.sin(x * freq + speed) * 14 * env * Math.cos(this.phase * 0.45);
        if (x === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      }
      ctx.stroke();
    }
  }

  drawAmbientWaves() {
    if (!window.SONICAM_IS_MOBILE_APP) return this.drawWebWaves();
    const { ctx, displayWidth: width, displayHeight: height } = this;
    if (!this.reduceMotion.matches) this.phase += 0.045;
    const count = Math.floor(width / 5);
    const gradient = ctx.createLinearGradient(0, 0, width, 0);
    gradient.addColorStop(0, '#704021');
    gradient.addColorStop(0.28, '#de8635');
    gradient.addColorStop(0.5, '#ffda91');
    gradient.addColorStop(0.72, '#de8635');
    gradient.addColorStop(1, '#704021');
    ctx.strokeStyle = gradient;
    ctx.lineWidth = 2.8;
    ctx.lineCap = 'round';
    ctx.beginPath();
    for (let i = 0; i < count; i++) {
      const t = (i + 0.5) / count;
      const envelope = Math.pow(Math.sin(t * Math.PI), 1.5);
      const pulse = 0.6 + 0.4 * Math.sin(t * 33 + this.phase);
      const texture = 0.3 + 0.7 * Math.abs(Math.sin(i * 1.77 + Math.sin(i * 3.9)));
      const size = 0.8 + height * 0.46 * envelope * pulse * texture;
      ctx.moveTo(width * t, height / 2 - size);
      ctx.lineTo(width * t, height / 2 + size);
    }
    ctx.stroke();
  }

  drawAnalyzingSweep() {
    const { ctx, displayWidth, displayHeight } = this;
    this.phase += 0.11;
    const barCount = 44;
    const barSpacing = 4;
    const barWidth = Math.max(2, (displayWidth - barSpacing * (barCount - 1)) / barCount);
    const sweepPos = ((Math.sin(this.phase * 0.35) + 1) / 2) * barCount;

    for (let i = 0; i < barCount; i++) {
      const dist = Math.abs(i - sweepPos);
      const spotlight = Math.exp(-(dist * dist) / 36);
      const pulse = 0.22 + 0.78 * spotlight * (0.65 + 0.35 * Math.sin(this.phase + i * 0.45));
      const barHeight = Math.max(6, pulse * (displayHeight - 14));
      const x = i * (barWidth + barSpacing);
      const y = (displayHeight - barHeight) / 2;

      const grad = ctx.createLinearGradient(0, y, 0, y + barHeight);
      grad.addColorStop(0, 'rgba(251, 191, 36, 0.95)');
      grad.addColorStop(0.5, 'rgba(229, 169, 80, 0.8)');
      grad.addColorStop(1, 'rgba(140, 74, 34, 0.3)');

      ctx.fillStyle = grad;
      this._drawRoundedTopBar(x, y, barWidth, barHeight, 3);
    }
  }

  drawFrequencyBars(data, isPlayback = false) {
    const { ctx, displayWidth, displayHeight, bufferLength } = this;
    const barCount = Math.min(bufferLength, 48);
    if (!barCount) return;
    const barSpacing = 4;
    const totalSpacing = barSpacing * (barCount - 1);
    const barWidth = Math.max(2, (displayWidth - totalSpacing) / barCount);

    for (let i = 0; i < barCount; i++) {
      const val = data[i] || 0;
      const percent = val / 255;
      const barHeight = Math.max(4, percent * (displayHeight - 12));
      const x = i * (barWidth + barSpacing);
      const y = displayHeight - barHeight;

      const grad = ctx.createLinearGradient(0, y, 0, displayHeight);
      if (isPlayback) {
        grad.addColorStop(0, '#f59e0b');
        grad.addColorStop(0.5, '#e5a950');
        grad.addColorStop(1, 'rgba(140, 74, 34, 0.25)');
      } else {
        grad.addColorStop(0, '#e5a950');
        grad.addColorStop(0.5, '#c87a3e');
        grad.addColorStop(1, 'rgba(120, 53, 15, 0.25)');
      }

      ctx.fillStyle = grad;
      this._drawRoundedTopBar(x, y, barWidth, barHeight, 3);

      if (percent > 0.4) {
        ctx.fillStyle = isPlayback ? '#fef3c7' : '#faf5ed';
        ctx.beginPath();
        ctx.arc(x + barWidth / 2, Math.max(2, y - 3), 1.5, 0, Math.PI * 2);
        ctx.fill();
      }
    }
  }

  drawSimulatedBeats() {
    const { ctx, displayWidth, displayHeight } = this;
    this.phase += 0.085;
    const barCount = 42;
    const barSpacing = 4;
    const barWidth = Math.max(2, (displayWidth - barSpacing * (barCount - 1)) / barCount);

    for (let i = 0; i < barCount; i++) {
      const wave = Math.sin(this.phase + i * 0.27) * 0.5 + 0.5;
      const shimmer = Math.cos(this.phase * 1.4 - i * 0.18) * 0.2 + 0.8;
      const beat = Math.pow(wave, 1.8) * shimmer;
      const barHeight = Math.max(5, beat * (displayHeight - 14));
      const x = i * (barWidth + barSpacing);
      const y = displayHeight - barHeight;

      const grad = ctx.createLinearGradient(0, y, 0, displayHeight);
      grad.addColorStop(0, '#f59e0b');
      grad.addColorStop(0.5, '#e5a950');
      grad.addColorStop(1, 'rgba(140, 74, 34, 0.2)');

      ctx.fillStyle = grad;
      this._drawRoundedTopBar(x, y, barWidth, barHeight, 3);
    }
  }
}
