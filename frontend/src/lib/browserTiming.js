export const EVENT_SCHEMA = "browser-timing-v1";
export const MAX_DURATION = 60_000;

// Key codes live only in this in-memory map to pair down/up. No code or text
// becomes part of the recording. Bind listeners to the practice region only.
export function createTimingCapture(start, duration = MAX_DURATION) {
  const pressed = new Map();
  const keyboard = [];
  const pointer = [];
  let checkedKeys = 0;
  let keyPairs = 0;
  let typing = 0;
  let checkedMoves = 1;
  let moves = 0;
  let distance = 0;
  const relative = (at) => at - start;
  const validTime = (at) => Number.isFinite(at) && at >= 0 && at <= duration;
  const orderedKeys = () => [...keyboard].sort((a, b) => a.start_ms - b.start_ms)
    .filter((key, index, sorted) => key.start_ms !== sorted[index - 1]?.start_ms);
  let visualKeys = -1, visualMoves = -1, notes = [], baton = [];

  function practiceProgress() {
    if (checkedKeys !== keyboard.length) {
      checkedKeys = keyboard.length;
      const keys = orderedKeys().filter(({ start_ms, end_ms }) => end_ms - start_ms >= 15 && end_ms - start_ms <= 500);
      keyPairs = keys.length;
      const intervals = keys.filter((key, index) => {
        const gap = key.start_ms - keys[index - 1]?.start_ms;
        return gap >= 20 && gap <= 1000;
      }).length;
      typing = Math.floor(100 * Math.min(1, keyPairs / 8, intervals / 6));
    }
    for (; checkedMoves < pointer.length; checkedMoves += 1) {
      const previous = pointer[checkedMoves - 1];
      const point = pointer[checkedMoves];
      const gap = point.at_ms - previous.at_ms;
      const step = Math.hypot(point.x - previous.x, point.y - previous.y);
      if (gap < 12 || gap > 250 || step < .001) continue;
      moves += 1;
      distance += step;
    }
    return {
      typing,
      movement: Math.floor(100 * Math.min(1, moves / 12, distance / .045)),
    };
  }

  return {
    keyDown(code, at) {
      const time = relative(at);
      if (code && validTime(time) && !pressed.has(code)) pressed.set(code, time);
    },
    keyUp(code, at) {
      const end = relative(at);
      const begin = pressed.get(code);
      pressed.delete(code);
      if (begin !== undefined && validTime(end) && end >= begin && keyboard.length < 384) {
        keyboard.push({ start_ms: begin, end_ms: end });
      }
    },
    pointer(kind, x, y, at) {
      const time = relative(at);
      const previous = pointer.at(-1);
      if (!validTime(time) || !Number.isFinite(x) || !Number.isFinite(y) || pointer.length >= 1024) return;
      if (previous && (time <= previous.at_ms || (kind === "move" && time - previous.at_ms < 24))) return;
      pointer.push({ at_ms: time, x: Math.min(1, Math.max(0, x)), y: Math.min(1, Math.max(0, y)), kind });
      return true;
    },
    clearHeld() {
      pressed.clear();
    },
    practiceProgress,
    visualSample() {
      if (visualKeys !== keyboard.length) {
        visualKeys = keyboard.length;
        notes = orderedKeys().slice(-120);
      }
      if (visualMoves !== pointer.length) {
        visualMoves = pointer.length;
        const stride = Math.max(1, Math.ceil(pointer.length / 96));
        baton = pointer.filter((_, index) => index % stride === 0 || index === pointer.length - 1);
      }
      return { notes, baton };
    },
    signalProgress() {
      return { ...practiceProgress(), keyPairs, pointerMoves: moves };
    },
    finish() {
      pressed.clear();
      return { schema_version: EVENT_SCHEMA, keyboard: orderedKeys(), pointer: [...pointer] };
    },
  };
}

export function capturePointer(capture, event, kind, area = event.currentTarget) {
  if (!event.isTrusted || event.pointerType === "touch" || !capture || !area) return;
  const { left, top, width, height } = area.getBoundingClientRect();
  const scale = Math.max(width, height);
  if (scale) return capture.pointer(kind, (event.clientX - left) / scale,
    (event.clientY - top) / scale, performance.now());
}

export function isTypingEvent(event) {
  // Works for native DOM events and React synthetic events (which wrap the native one).
  return event.isTrusted && !event.repeat && !(event.nativeEvent ?? event).isComposing && !event.ctrlKey &&
    !event.metaKey && !event.altKey;
}
