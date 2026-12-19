// FB1 uses unsigned seconds on a wall-clock calendar (no UTC offset).
function withChecksum(bytes) {
  let crc = 0;
  for (const b of bytes) {
    crc ^= b;
    for (let k=0;k<8;k++) crc = ((crc<<1) ^ (crc&128 ? 7 : 0)) & 255;
  }
  return [...bytes, crc];
}

function frameBell(seconds, label = "") {
  const rate = 48000, samples = new Float32Array(3 * rate);
  const tau = 2 * Math.PI;
  // Short edge fades keep most of each 10 ms sweep at full amplitude.
  const click = new Float32Array(480);
  let peak = 0;
  for (let i = 0; i < click.length; i++) {
    const t = i / rate;
    const fade = Math.min(i, click.length-1-i, 24)/24;
    click[i] = fade * Math.sin(tau*(800*t + 300000*t*t));
    peak = Math.max(peak, Math.abs(click[i]));
  }
  for (let i = 0; i < click.length; i++) click[i] /= peak;
  for (const offset of [0, 134400, 143520]) samples.set(click, offset);
  function tone(index, length, hz, level) {
    for (let i=0;i<length;i++) {
      const fade = Math.min(i,length-1-i,144)/144;
      samples[index+i] += level * fade * Math.sin(tau*hz*i/rate);
    }
  }
  const bytes = withChecksum([seconds>>>24, seconds>>>16&255, seconds>>>8&255, seconds&255]);
  let index = 9600;
  for (let repeat=0;repeat<3;repeat++) {
    for (const b of bytes) {
      for (let shift=6;shift>=0;shift-=2) {
        const hz = 1000 + 600*((b>>shift)&3);
        tone(index,1920,hz,.24);
        index += 1920;
      }
    }
  }
  if (label) {
    const alphabet = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ -/";
    if (label.length > 10) throw new RangeError("Label exceeds ten characters");
    // Four marker bits and ten six-bit slots. Zero pads unused slots.
    let bits = "1010";
    for (const ch of label) {
      const code = alphabet.indexOf(ch)+1;
      if (!code) throw new RangeError("Invalid label character");
      bits += code.toString(2).padStart(6,"0");
    }
    const data = bits.padEnd(64,"0").match(/.{8}/g).map(b=>parseInt(b,2));
    const packet = withChecksum(data).map(b=>b.toString(2).padStart(8,"0")).join("");
    // Use frequencies between timestamp tones so both channels play together.
    const frequencies = [1200,1400,1800,2000,2400,2600,3000,3200];
    for (let repeat=0;repeat<3;repeat++) {
      let pos = 9600 + repeat*38400;
      for (const symbol of packet.match(/.../g)) {
        tone(pos,1536,frequencies[parseInt(symbol,2)],.20);
        pos += 1536;
      }
    }
  }
  return samples;
}
// Keep the entire countdown and FB1 on one sample clock.
function clapAudio(seconds, label, delay) {
  const rate = 48000;
  const onset = Math.round(delay*rate);
  const samples = new Float32Array(onset + 3*rate);
  function beep(start, duration, hz, level) {
    const offset = Math.round(start*rate);
    const length = Math.round(duration*rate);
    for (let i=0; i<length; i++) {
      const fade = Math.min(i,length-1-i,240)/240;
      samples[offset+i] = level*fade*Math.sin(2*Math.PI*hz*i/rate);
    }
  }
  beep(0, .055, 720, .32);
  if (delay > 2) {
    beep(delay-1.5, .10, 330, .28);
    beep(delay-1, .10, 330, .28);
    beep(delay-.5, .35, 660, .28);
  }
  samples.set(frameBell(seconds,label),onset);
  return samples;
}
if (typeof module !== "undefined") {
  module.exports = frameBell;
  module.exports.clapAudio = clapAudio;
}
