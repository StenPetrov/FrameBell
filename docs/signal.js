// FB1 uses unsigned seconds on a wall-clock calendar (no UTC offset).
function frameBell(seconds) {
  const rate = 48000, samples = new Float32Array(3 * rate);
  const tau = 2 * Math.PI;
  for (const offset of [0, 134400, 143520]) {
    for (let i = 0; i < 480; i++) {
      const t = i / rate;
      samples[offset+i] = .94 * Math.sin(Math.PI*i/480)**2 *
        Math.sin(tau*(800*t + 300000*t*t));
    }
  }
  const bytes = [seconds>>>24, seconds>>>16&255, seconds>>>8&255, seconds&255];
  let crc = 0;
  for (const b of bytes) {
    crc ^= b;
    for (let k=0;k<8;k++) crc = ((crc<<1) ^ (crc&128 ? 7 : 0)) & 255;
  }
  bytes.push(crc);
  let index = 9600;
  for (let repeat=0;repeat<3;repeat++) {
    for (const b of bytes) {
      for (let shift=6;shift>=0;shift-=2) {
        const hz = 1000 + 600*((b>>shift)&3);
        for (let i=0;i<1920;i++) {
          const fade = Math.min(i,1919-i,144)/144;
          samples[index++] = .24 * fade * Math.sin(tau*hz*i/rate);
        }
      }
    }
  }
  return samples;
}
if (typeof module !== "undefined") module.exports = frameBell;
