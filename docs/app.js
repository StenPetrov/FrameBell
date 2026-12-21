const $ = id => document.getElementById(id);
function readSetting(name) {
  try {
    return localStorage.getItem("framebell.slate."+name);
  } catch (error) {
    return null;
  }
}
function saveSetting(name) {
  try {
    const field = $(name);
    localStorage.setItem("framebell.slate."+name, field.type==="checkbox" ? field.checked : field.value);
  } catch (error) {
    $("storageNote").textContent = "Browser storage unavailable. Changes apply to this page only.";
  }
}
function updateSettings() {
  const hints = {
    immediate:"Tap Clap to start the selected delay.",
    preload:"Tap Clap once to pre-load, then tap anywhere to start the delay.",
    hold:"Tap Clap to start the delay, or hold for one second to pre-load and tap anywhere."
  };
  $("clap").title = $("behaviorHint").textContent = hints[$("behavior").value];
  $("view").disabled = $("behavior").value === "immediate";
  $("durationText").textContent = Number($("duration").value).toFixed(2)+" s";
}
for (const field of document.querySelectorAll("#settings select, #settings input")) {
  const saved = readSetting(field.id);
  if (field.type === "checkbox") field.checked = saved === null ? field.defaultChecked : saved === "true";
  else if (Array.from(field.options).some(option => option.value === saved)) field.value = saved;
  field.onchange = () => {
    saveSetting(field.id);
    updateSettings();
  };
}
updateSettings();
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
  const generated = saved && saved.match(/^[A-Z]{5}-(\d+)$/);
  $("label").value = saved === null || generated
    ? defaultLabel(new Date(), generated ? generated[1] : "1")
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
  input.classList.add("advanced");
  setTimeout(()=>input.classList.remove("advanced"),1200);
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
  root.classList.remove("minimal");
  $("clap").disabled = false;
  $("delay").disabled = false;
  $("slate").style.removeProperty("--progress");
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
    const stamp = audio.getOutputTimestamp && audio.getOutputTimestamp();
    if (stamp && stamp.performanceTime > 0) {
      const age = (performance.now()-stamp.performanceTime)/1000;
      const estimate = stamp.contextTime + age;
      if (age >= 0 && age < .25 && estimate >= now-.5 && estimate <= now) return estimate;
    }
  } catch (error) {
    // The audio clock also works on browsers without output timestamps.
  }
  return now;
}
async function clap() {
  if (busy || $("slate").hidden || document.querySelector("dialog[open]")) return;
  busy = true;
  disarm();
  const delay = Number($("delay").value);
  const duration = Number($("duration").value);
  const flashEnabled = $("flash").checked;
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
    $("endFlash").onanimationend = null;
    $("endFlash").hidden = true;
    window.removeEventListener("pagehide", interrupt);
    if (ctx) ctx.removeEventListener("statechange", checkState);
    if (source) {
      source.onended = null;
      source.disconnect();
    }
    if (!completed && ctx) {
      const failed = ctx;
      ctx = null;
      if (failed.state !== "closed" && failed.close) failed.close().catch(()=>{});
    }
    reset(completed ? "FrameBell Ready" : "Stopped · retry");
    if (completed) advanceLabel();
  }
  function interrupt() { finish(false); }
  function checkState() {
    if (ctx.state !== "running") interrupt();
  }
  try {
    if (!ctx || ctx.state === "closed") {
      ctx = window.AudioContext ? new AudioContext({latencyHint:"interactive"}) : new window.webkitAudioContext();
    }
    if (ctx.state && ctx.state !== "running") {
      await Promise.race([ctx.resume(),new Promise((_,reject)=>{
        watchdog = setTimeout(reject,3000);
      })]);
      clearTimeout(watchdog);
      if (ctx.state !== "running") return interrupt();
    }
    const date = new Date(Date.now()+delay*1000);
    const label = $("label").value;
    $("labelQR").textContent = "";
    $("slate").classList.toggle("has-label",Boolean(label) || duration !== 3);
    if (label || duration !== 3) {
      const code = qrcode(1,"Q");
      const prefix = duration === 3 ? "L" : String(duration);
      code.addData(prefix+":"+String(date.getMilliseconds()).padStart(3,"0")+":"+label,"Alphanumeric");
      code.make();
      $("labelQR").innerHTML = code.createSvgTag({cellSize:4,margin:16,scalable:true});
    }
    const signal = clapAudio(Math.floor((date.getTime()-date.getTimezoneOffset()*60000)/1000), label, delay, duration);
    source = ctx.createBufferSource();
    source.buffer = ctx.createBuffer(1,signal.length,48000);
    source.buffer.getChannelData(0).set(signal);
    source.connect(ctx.destination);
    const start = ctx.currentTime;
    const when = start + delay;
    let audioEnded = false, visualEnded = false;
    ctx.addEventListener("statechange",checkState);
    window.addEventListener("pagehide",interrupt);
    source.onended = () => {
      if (ctx.currentTime < when+duration-.02) return interrupt();
      audioEnded = true;
      if (visualEnded) finish(true);
    };
    watchdog = setTimeout(interrupt,(delay+duration+3)*1000);
    source.start(start);
    function animate() {
      const elapsed = playbackTime(ctx) - when;
      if (elapsed >= duration) {
        if (!$("slate").classList.contains("playing")) return interrupt();
        if (!flashEnabled) {
          visualEnded = true;
          if (audioEnded) finish(true);
          return;
        }
        // Start on the first display refresh at the end of the audio timeline.
        const flash = $("endFlash");
        flash.onanimationend = () => {
          flash.hidden = true;
          visualEnded = true;
          if (audioEnded) finish(true);
        };
        flash.hidden = false;
        return;
      }
      display(new Date(date.getTime()+elapsed*1000));
      if (elapsed < 0 && delay > .5) {
        $("slate").style.setProperty("--progress",Math.max(0,100*(1+elapsed/delay))+"%");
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
  } catch (error) { interrupt(); }
}
const root = document.documentElement;
let holdTimer, heldPointer, triggerPressed = false;
function stopHold() {
  clearTimeout(holdTimer);
  heldPointer = undefined;
}
function disarm() {
  stopHold();
  triggerPressed = false;
  if (!root.classList.contains("armed")) return;
  root.classList.remove("armed");
  if (!busy) root.classList.remove("minimal");
  $("trigger").hidden = true;
  $("status").textContent = "FrameBell Ready";
}
function arm() {
  if (busy || $("slate").hidden) return;
  root.classList.add("armed");
  root.classList.toggle("minimal",$("view").value === "minimal");
  $("trigger").hidden = false;
  $("status").textContent = "Tap anywhere";
}
$("clap").addEventListener("contextmenu", e => e.preventDefault());
if (!window.PointerEvent) {
  // Older touch browsers deliver a synthetic click after touchend.
  $("clap").addEventListener("touchstart", e => {
    if ($("behavior").value === "hold" && e.touches.length === 1 && !busy) {
      holdTimer = setTimeout(arm,1000);
    }
  });
  $("clap").addEventListener("touchend", e => {
    stopHold();
    if (root.classList.contains("armed")) e.preventDefault();
  });
  $("clap").addEventListener("touchcancel",stopHold);
  $("trigger").addEventListener("touchstart",()=>{ triggerPressed = true; });
  $("trigger").addEventListener("mousedown",()=>{ triggerPressed = true; });
}
$("clap").addEventListener("pointerdown", e => {
  if ($("behavior").value !== "hold") return;
  if (!e.isPrimary || e.button !== 0 || busy || root.classList.contains("armed")) return;
  heldPointer = e.pointerId;
  $("clap").setPointerCapture(heldPointer);
  holdTimer = setTimeout(arm, 1000);
});
for (const event of ["pointerup","pointercancel","lostpointercapture"]) {
  $("clap").addEventListener(event, e => {
    if (heldPointer === e.pointerId) stopHold();
  });
}
window.addEventListener("pagehide", disarm);
document.addEventListener("visibilitychange", () => { if (document.hidden) disarm(); });
// A touch browser may retarget the release click to the overlay. Only
// accept a click that began there, or a keyboard/assistive activation.
$("trigger").onpointerdown = () => { triggerPressed = true; };
$("trigger").onpointercancel = () => { triggerPressed = false; };
$("clap").onclick = () => {
  if (!root.classList.contains("armed")) {
    if ($("behavior").value === "preload") arm();
    else clap();
  }
};
$("trigger").onclick = e => {
  if (e.detail && !triggerPressed) return;
  clap();
};
document.addEventListener("keydown",e=>{
  if (e.key==="Escape" && document.querySelector("dialog.fallback[open]")) {
    closeDialog(document.querySelector("dialog.fallback[open]"));
    return;
  }
  if (root.classList.contains("armed")) {
    e.preventDefault();
    if (e.key === "Escape") disarm();
    if (!e.repeat && (e.code === "Space" || e.key === "Enter")) $("trigger").click();
    return;
  }
  if (e.key==="Escape" && document.body.classList.contains("expanded") && !document.querySelector("dialog[open]")) {
    $("expand").click();
  }
  if (e.code==="Space" && !e.repeat && !e.target.closest("button,input,select,dialog") && !$("slate").hidden) {
    e.preventDefault();
    $("clap").click();
  }
});
function openDialog(dialog) {
  if (dialog.showModal) return dialog.showModal();
  dialog.classList.add("fallback");
  document.body.classList.add("dialog-open");
  dialog.setAttribute("open","");
  dialog.querySelector(".close").focus();
}
function closeDialog(dialog) {
  if (dialog.close) return dialog.close();
  dialog.removeAttribute("open");
  document.body.classList.remove("dialog-open");
  $(dialog.id==="guide" ? "help" : "account").focus();
}
$("help").onclick = ()=>openDialog($("guide"));
document.querySelectorAll(".close").forEach(b=>b.onclick=()=>closeDialog(b.closest("dialog")));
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
  } catch (error) {
    setExpanded(true);
  }
};
if (navigator.standalone || matchMedia("(display-mode: standalone)").matches) setExpanded(true);
let labelInitialized = false;
function route(){
  disarm();
  const pages = {slate:"Sync slate",trim:"Trim clips",settings:"Settings"};
  const id = Object.keys(pages).find(name=>location.hash==="#"+name) || "slate";
  document.body.classList.toggle("on-slate",id==="slate");
  if (id==="slate" && !labelInitialized) {
    restoreLabel();
    labelInitialized = true;
  }
  for (const name of Object.keys(pages)) $(name).hidden = name!==id;
  document.querySelectorAll("nav a").forEach(a=>{
    if (a.hash==="#"+id) a.setAttribute("aria-current","page");
    else a.removeAttribute("aria-current");
  });
  document.title="FrameBell · "+pages[id];
}
window.addEventListener("hashchange",route);
route();
