let audio;
const preference = "cadence.tick";

export function tickEnabled() {
  try { return localStorage.getItem(preference) === "on"; }
  catch { return false; }
}

export function unlockTick() {
  const Context = globalThis.AudioContext ?? globalThis.webkitAudioContext;
  if (!Context || !tickEnabled()) return;
  try {
    audio ??= new Context();
    audio.resume().catch(() => {});
  } catch { /* Audio can be unavailable on managed devices. */ }
}

export function setTickEnabled(enabled) {
  try { localStorage.setItem(preference, enabled ? "on" : "off"); }
  catch { return; }
  if (enabled) unlockTick();
}

export function playTick() {
  if (audio?.state !== "running" || document.hidden || !tickEnabled()) return;
  const oscillator = audio.createOscillator();
  const volume = audio.createGain();
  const start = audio.currentTime;
  oscillator.frequency.value = 1050;
  volume.gain.setValueAtTime(.045, start);
  volume.gain.exponentialRampToValueAtTime(.001, start + .047);
  oscillator.connect(volume).connect(audio.destination);
  oscillator.start(start);
  oscillator.stop(start + .05);
}
