const $ = id => document.getElementById(id);
$("label").oninput = e => {
  const input = e.target;
  const clean = value => value.replace(/[^0-9a-zA-Z /-]/g,"").toUpperCase().slice(0,10);
  const cursor = clean(input.value.slice(0,input.selectionStart)).length;
  input.value = clean(input.value);
  input.setSelectionRange(cursor,cursor);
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
  $("label").readOnly = false;
  $("slate").classList.remove("busy","playing");
  $("status").textContent = status;
  idle();
}
async function clap() {
  if (busy || $("slate").hidden || document.querySelector("dialog[open]")) return;
  busy = true;
  $("clap").disabled = true;
  $("label").readOnly = true;
  $("slate").classList.add("busy");
  $("status").textContent = "Get ready";
  try {
    ctx ??= new AudioContext({latencyHint:"interactive"});
    await ctx.resume();
    const when = ctx.currentTime + .5;
    const date = new Date(Date.now()+500);
    const label = $("label").value;
    $("labelQR").replaceChildren();
    if (label) {
      const code = qrcode(1,"Q");
      code.addData("L:"+String(date.getMilliseconds()).padStart(3,"0")+":"+label,"Alphanumeric");
      code.make();
      $("labelQR").innerHTML = code.createSvgTag({cellSize:4,margin:16,scalable:true});
    }
    const signal = frameBell(Math.floor((date.getTime()-date.getTimezoneOffset()*60000)/1000), label);
    const source = ctx.createBufferSource();
    source.buffer = ctx.createBuffer(1,signal.length,48000);
    source.buffer.copyToChannel(signal,0);
    source.connect(ctx.destination);
    source.start(when);
    function animate() {
      const position = ctx.getOutputTimestamp?.();
      const elapsed = (position?.performanceTime ? position.contextTime +
        (performance.now()-position.performanceTime)/1000 : ctx.currentTime) - when;
      if (elapsed >= 3) {
        reset("FrameBell Ready");
        advanceLabel();
        return;
      }
      display(new Date(date.getTime()+elapsed*1000));
      if (elapsed >= 0) {
        $("status").textContent = "Playing";
        $("slate").classList.add("playing");
        bits(Math.floor(elapsed*256));
      }
      requestAnimationFrame(animate);
    }
    requestAnimationFrame(animate);
  } catch (e) { reset("Audio unavailable · try again"); }
}
$("clap").onclick = clap;
document.addEventListener("keydown",e=>{
  if (e.code==="Space" && !e.repeat && !e.target.closest("button,input,dialog") && !$("slate").hidden) {
    e.preventDefault();
    clap();
  }
});
$("help").onclick = ()=>$("guide").showModal();
document.querySelectorAll(".close").forEach(b=>b.onclick=()=>b.closest("dialog").close());
if(!document.fullscreenEnabled) $("expand").hidden=true;
$("expand").onclick=()=>document.fullscreenElement ? document.exitFullscreen() : document.documentElement.requestFullscreen();
function route(){
  const trim = location.hash==="#trim";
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
