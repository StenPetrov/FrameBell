const $ = id => document.getElementById(id);
function readSetting(name) {
  try {
    return localStorage.getItem("framebell.slate."+name);
  } catch {
    return null;
  }
}
function saveSetting(name) {
  try {
    localStorage.setItem("framebell.slate."+name, $(name).value);
  } catch {
    // The slate still works when browser storage is unavailable.
  }
}
const savedDelay = readSetting("delay");
if (Array.from($("delay").options).some(option => option.value === savedDelay)) {
  $("delay").value = savedDelay;
}
$("delay").onchange = () => saveSetting("delay");
function defaultLabel(now, suffix = "1") {
  const letter = n => String.fromCharCode(65 + ((n % 26) + 26) % 26);
  // The specified day > 'Z' (90) comparison is false for every calendar day.
  return letter(now.getFullYear()-2025) + letter(now.getMonth()+1)
    + "B" + letter(now.getDate()) + letter(now.getHours()) + "-" + suffix;
}
function cleanLabel(value) {
  return value.replace(/[^0-9a-zA-Z /-]/g,"").toUpperCase().slice(0,10);
}
function restoreLabel() {
  const saved = readSetting("label");
  // An empty string means the user deliberately cleared the optional label.
  const generated = saved?.match(/^[A-Z]{5}-(\d+)$/);
  $("label").value = saved === null || generated
    ? defaultLabel(new Date(), generated?.[1])
    : cleanLabel(saved);
  if ($("label").value !== saved) saveSetting("label");
}
$("label").oninput = e => {
  const input = e.target;
  const cursor = cleanLabel(input.value.slice(0,input.selectionStart)).length;
  input.value = cleanLabel(input.value);
  input.setSelectionRange(cursor,cursor);
  saveSetting("label");
};
let ctx, busy = false, shown;
function advanceLabel() {
  const input = $("label");
  const next = input.value.replace(/\d+$/, n => String(Number(n)+1).padStart(n.length,"0"));
  if (next === input.value) return;
  if (next.length > input.maxLength) {
    $("status").textContent = "Label full · edit before next take";
  } else {
    input.value = next;
    saveSetting("label");
  }
  input.animate([{backgroundColor:"#ffda42",color:"#141414"}, {backgroundColor:"#17191e",color:"#fff"}],
                {duration:600,iterations:2});
}
const dots = Array.from({length:8},()=> $("dots").appendChild(document.createElement("i")));
[8,18,32,15,48,78,38,100,55,27,68,40,18,32,12,7].forEach((h,i)=>{
  const bar = $("wave").appendChild(document.createElement("i"));
  bar.style.height = h+"%";
  bar.style.animationDelay = -i*.13+"s";
});
function display(d) {
  const iso = new Date(d.getTime()-d.getTimezoneOffset()*60000).toISOString().slice(0,-1);
  $("iso").textContent = iso;
  if (iso.slice(0,19) === shown) return;
  shown = iso.slice(0,19);
  for(const [id,value] of [["date",iso.slice(0,10)],["time",iso.slice(11,19)]]) {
    if ($(id).textContent===value) continue;
    $(id).textContent = value;
    // Both strings fit version 1 even at the highest correction level.
    const code = qrcode(1,"H");
    code.addData(value,"Alphanumeric");
    code.make();
    $(id+"QR").innerHTML = code.createSvgTag({cellSize:4,margin:16,scalable:true});
  }
}
function bits(value) {
  dots.forEach((dot,i)=>dot.classList.toggle("on",Boolean(value & (128>>i))));
}
function idle() {
  if (!busy) {
    display(new Date());
    bits(0b01011010);
  }
}
idle();
setInterval(idle,33);
function reset(status) {
  busy = false;
  $("clap").disabled = false;
  $("delay").disabled = false;
  $("clap").style.removeProperty("--progress");
  $("label").readOnly = false;
  $("slate").classList.remove("busy","playing","counting");
  $("status").textContent = status;
  idle();
}
function playbackTime(audio) {
  const now = audio.currentTime;
  // An output timestamp from before a phone resumed can be seconds out of
  // date. Only use it to compensate for a plausible output latency.
  try {
    const stamp = audio.getOutputTimestamp?.();
    if (stamp?.performanceTime > 0) {
      const age = (performance.now()-stamp.performanceTime)/1000;
      const estimate = stamp.contextTime + age;
      if (age >= 0 && age < .25 && estimate >= now-.5 && estimate <= now) return estimate;
    }
  } catch {
    // The audio clock also works on browsers without output timestamps.
  }
  return now;
}
async function clap() {
  if (busy || $("slate").hidden || document.querySelector("dialog[open]")) return;
  busy = true;
  const delay = Number($("delay").value);
  $("delay").disabled = true;
  $("clap").disabled = true;
  $("label").readOnly = true;
  $("slate").classList.add("busy");
  $("slate").classList.toggle("counting",delay > .5);
  $("status").textContent = "Get ready";
  let source, frame, watchdog;
  let finished = false;
  function finish(completed) {
    if (finished) return;
    finished = true;
    clearTimeout(watchdog);
    cancelAnimationFrame(frame);
    window.removeEventListener("pagehide", interrupt);
    ctx?.removeEventListener("statechange", checkState);
    if (source) {
      source.onended = null;
      source.disconnect();
    }
    if (!completed && ctx) {
      const failed = ctx;
      ctx = null;
      if (failed.state !== "closed") failed.close().catch(()=>{});
    }
    reset(completed ? "FrameBell Ready" : "Stopped · retry");
    if (completed) advanceLabel();
  }
  function interrupt() { finish(false); }
  function checkState() {
    if (ctx.state !== "running") interrupt();
  }
  try {
    if (!ctx || ctx.state === "closed") ctx = new AudioContext({latencyHint:"interactive"});
    if (ctx.state !== "running") {
      await Promise.race([ctx.resume(),new Promise((_,reject)=>{
        watchdog = setTimeout(reject,3000);
      })]);
      clearTimeout(watchdog);
      if (ctx.state !== "running") return interrupt();
    }
    const date = new Date(Date.now()+delay*1000);
    const label = $("label").value;
    $("labelQR").replaceChildren();
    if (label) {
      const code = qrcode(1,"Q");
      code.addData("L:"+String(date.getMilliseconds()).padStart(3,"0")+":"+label,"Alphanumeric");
      code.make();
      $("labelQR").innerHTML = code.createSvgTag({cellSize:4,margin:16,scalable:true});
    }
    const signal = clapAudio(Math.floor((date.getTime()-date.getTimezoneOffset()*60000)/1000), label, delay);
    source = ctx.createBufferSource();
    source.buffer = ctx.createBuffer(1,signal.length,48000);
    source.buffer.copyToChannel(signal,0);
    source.connect(ctx.destination);
    const start = ctx.currentTime;
    const when = start + delay;
    let audioEnded = false, visualEnded = false;
    ctx.addEventListener("statechange",checkState);
    window.addEventListener("pagehide",interrupt);
    source.onended = () => {
      if (ctx.currentTime < when+3-.02) return interrupt();
      audioEnded = true;
      if (visualEnded) finish(true);
    };
    watchdog = setTimeout(interrupt,(delay+6)*1000);
    source.start(start);
    function animate() {
      const elapsed = playbackTime(ctx) - when;
      if (elapsed >= 3) {
        if (!$("slate").classList.contains("playing")) return interrupt();
        visualEnded = true;
        if (audioEnded) finish(true);
        return;
      }
      display(new Date(date.getTime()+elapsed*1000));
      if (elapsed < 0 && delay > .5) {
        $("clap").style.setProperty("--progress",Math.max(0,100*(1+elapsed/delay))+"%");
      } else if (elapsed >= 0) {
        if (!$("slate").classList.contains("playing")) {
          $("status").textContent = "Playing";
          $("slate").classList.remove("counting");
          $("slate").classList.add("playing");
        }
        bits(Math.floor(elapsed*256));
      }
      frame = requestAnimationFrame(animate);
    }
    frame = requestAnimationFrame(animate);
  } catch { interrupt(); }
}
$("clap").onclick = clap;
document.addEventListener("keydown",e=>{
  if (e.key==="Escape" && document.body.classList.contains("expanded") && !document.querySelector("dialog[open]")) {
    $("expand").click();
  }
  if (e.code==="Space" && !e.repeat && !e.target.closest("button,input,select,dialog") && !$("slate").hidden) {
    e.preventDefault();
    clap();
  }
});
$("help").onclick = ()=>$("guide").showModal();
document.querySelectorAll(".close").forEach(b=>b.onclick=()=>b.closest("dialog").close());
const root = document.documentElement;
const nativeFullscreen = () => document.fullscreenElement || document.webkitFullscreenElement;
function setExpanded(on) {
  document.body.classList.toggle("expanded",on);
  const title = on ? "Exit fullscreen" : "Enter fullscreen";
  $("expand").title = title;
  $("expand").setAttribute("aria-label",title);
  $("expand").querySelector("path").setAttribute("d",on
    ? "M9 4v5H4m16 0h-5V4m0 16v-5h5M4 15h5v5"
    : "M4 9V4h5m6 0h5v5m0 6v5h-5m-6 0H4v-5");
}
for (const event of ["fullscreenchange","webkitfullscreenchange"]) {
  document.addEventListener(event,()=>setExpanded(Boolean(nativeFullscreen())));
}
$("expand").onclick=async ()=>{
  if (document.body.classList.contains("expanded")) {
    setExpanded(false);
    if (nativeFullscreen()) await (document.exitFullscreen || document.webkitExitFullscreen).call(document);
    return;
  }
  // The compact slate also works when the browser reserves fullscreen for video.
  setExpanded(true);
  window.scrollTo(0,0);
  try {
    if (document.fullscreenEnabled) await root.requestFullscreen({navigationUI:"hide"});
    else if (document.webkitFullscreenEnabled) await root.webkitRequestFullscreen();
  } catch {
    setExpanded(true);
  }
};
if (navigator.standalone || matchMedia("(display-mode: standalone)").matches) setExpanded(true);
let labelInitialized = false;
function route(){
  const trim = location.hash==="#trim";
  if (!trim && !labelInitialized) {
    restoreLabel();
    labelInitialized = true;
  }
  $("trim").hidden=!trim;
  $("slate").hidden=trim;
  document.querySelectorAll("nav a").forEach(a=>{
    if (a.hash===(trim?"#trim":"#slate")) a.setAttribute("aria-current","page");
    else a.removeAttribute("aria-current");
  });
  document.title="FrameBell · "+(trim?"Trim clips":"Sync slate");
}
window.addEventListener("hashchange",route);
route();
