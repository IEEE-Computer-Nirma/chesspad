// Smooth client-side clock synced to server snapshots
function formatClockMs(ms, untimed) {
  if (untimed) return '∞';
  const clamped = Math.max(0, ms);
  if (clamped < 20_000) {
    const totalTenths = Math.floor(clamped / 100);
    const tenths = totalTenths % 10;
    const totalSec = Math.floor(totalTenths / 10);
    const minutes = Math.floor(totalSec / 60);
    const seconds = totalSec % 60;
    return `${minutes}:${String(seconds).padStart(2, '0')}.${tenths}`;
  }
  const totalSeconds = Math.ceil(clamped / 1000);
  const minutes = Math.floor(totalSeconds / 60);
  const seconds = totalSeconds % 60;
  const hours = Math.floor(minutes / 60);
  const remMins = minutes % 60;
  if (hours > 0) {
    return `${hours}:${String(remMins).padStart(2, '0')}:${String(seconds).padStart(2, '0')}`;
  }
  return `${minutes}:${String(seconds).padStart(2, '0')}`;
}

class ClockTicker {
  constructor(onTick) {
    this.onTick = onTick;
    this.snapshot = null;
    this.syncedAtPerf = 0;
    this.timerId = null;
  }

  sync(clockSnapshot) {
    const unchanged =
      this.snapshot &&
      clockSnapshot &&
      this.snapshot.running === clockSnapshot.running &&
      this.snapshot.active_side === clockSnapshot.active_side &&
      this.snapshot.white_ms === clockSnapshot.white_ms &&
      this.snapshot.black_ms === clockSnapshot.black_ms &&
      this.snapshot.untimed === clockSnapshot.untimed;

    this.snapshot = clockSnapshot;
    if (!unchanged) {
      this.syncedAtPerf = performance.now();
    }
    this.emit();
    if (this.timerId) {
      clearInterval(this.timerId);
      this.timerId = null;
    }
    if (clockSnapshot && !clockSnapshot.untimed && clockSnapshot.running) {
      this.timerId = setInterval(() => this.emit(), 100);
    }
  }

  stop() {
    if (this.timerId) {
      clearInterval(this.timerId);
      this.timerId = null;
    }
  }

  emit() {
    if (!this.snapshot) return;
    let whiteMs = this.snapshot.white_ms;
    let blackMs = this.snapshot.black_ms;
    if (!this.snapshot.untimed && this.snapshot.running && this.snapshot.active_side) {
      const elapsed = Math.max(0, Math.floor(performance.now() - this.syncedAtPerf));
      if (this.snapshot.active_side === 'white') {
        whiteMs = Math.max(0, whiteMs - elapsed);
      } else {
        blackMs = Math.max(0, blackMs - elapsed);
      }
    }
    this.onTick({
      untimed: this.snapshot.untimed,
      running: this.snapshot.running,
      active_side: this.snapshot.active_side,
      whiteMs,
      blackMs,
    });
  }
}
