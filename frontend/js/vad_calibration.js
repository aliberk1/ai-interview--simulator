// Use quiet frames so a cough or early speech does not become the noise floor.
export function createCalibration() {
  const frames = [];
  let started;
  let floor = 0;
  return (now, rms, listening) => {
    if (started === undefined && listening) started = now;
    if (started !== undefined && frames.length < 512 && now - started < 2000 && listening) {
      frames.push(rms);
      if (frames.length % 8 === 0) {
        const sorted = frames.slice().sort((a,b) => a - b);
        floor = Math.min(0.09, sorted[Math.floor(sorted.length * 0.2)] * 1.8);
      }
    }
    return Math.max(0.015, floor);
  };
}
