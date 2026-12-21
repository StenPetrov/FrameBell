// Leave empty when API and UI share an origin. Set the cloud origin for Pages.
const API = "";
let token = "";
try { token = sessionStorage.getItem("framebell") || ""; } catch (error) { /* Storage disabled. */ }
let pro = false;
const downloads = [];
async function request(path,body) {
  if(!API && (location.hostname.endsWith(".github.io") || location.protocol==="file:")) {
    throw Error("The trimming server has not been connected to this site.");
  }
  const headers = token ? {Authorization:"Bearer "+token} : {};
  if(typeof body==="string") headers["Content-Type"]="application/json";
  let response;
  try {
    response = await fetch(API+"/api/"+path,{headers,method:body===undefined?"GET":"POST",body});
  } catch (error) {
    throw Error("Could not reach the FrameBell server.");
  }
  if(!response.ok) {
    const data = await response.json().catch(()=>({}));
    if(response.status===401) signOut();
    throw Error(typeof data.detail==="string" ? data.detail : "Request failed. Check your input and server configuration.");
  }
  return response;
}
function setPlan(paid, localPro=false) {
  pro = paid;
  $("account").textContent = pro?"Pro account":token?"Upgrade to Pro":"Get Pro";
  $("auth").hidden = Boolean(token);
  $("billing").hidden = !token;
  $("pay").hidden = localPro;
  $("pay").textContent = pro?"Manage subscription":"Subscribe";
  $("files").multiple = pro;
  $("embed").disabled = !pro;
  $("split").disabled = !pro;
  if(!pro) $("split").checked=false;
  if(!pro) $("embed").checked=false;
  $("limit").textContent=pro?"Up to 10 clips · 1 GiB total":"One clip free · Multiple clips with Pro";
}
function signOut(){
  try { sessionStorage.removeItem("framebell"); } catch (error) { /* Storage disabled. */ }
  token="";
  $("files").value="";
  $("files").onchange();
  setPlan(false);
}
async function refresh() {
  if(!token) return;
  try {
    const user = await (await request("me")).json();
    setPlan(user.pro,user.local_pro);
    $("message").textContent=user.email+(user.local_pro?" · Local Pro active":"");
  } catch(e) { $("message").textContent=e.message; }
}
$("account").onclick=()=>{ openDialog($("login")); refresh(); };
$("copy").onclick=async ()=>{
  try {
    await navigator.clipboard.writeText(token);
    $("message").textContent="API token copied. Keep it private. Signing out revokes it.";
  } catch (error) { $("message").textContent="Clipboard unavailable. Use the login API to request a token."; }
};
let authAction = "login";
$("auth").addEventListener("click",e=>{
  if (e.target.tagName==="BUTTON") authAction = e.target.value || "login";
});
$("auth").onsubmit=async e=>{
  e.preventDefault();
  const form=e.currentTarget;
  try {
    const action = e.submitter ? e.submitter.value || "login" : authAction;
    authAction = "login";
    const response=await request("auth/"+action,
      JSON.stringify({email:form[0].value,password:form[1].value}));
    token=(await response.json()).token;
    try { sessionStorage.setItem("framebell",token); } catch (error) { /* Keep the session in memory. */ }
    form.reset();
    setPlan(false);
    await refresh();
  } catch(err) { $("message").textContent=err.message; }
};
$("pay").onclick=async ()=>{
  $("pay").disabled=true;
  try { location.assign((await (await request("billing",null)).json()).url); }
  catch(err) { $("message").textContent=err.message; }
  finally { $("pay").disabled=false; }
};
$("logout").onclick=async ()=>{
  try { await request("logout",null); }
  catch(err) { $("message").textContent=err.message; }
  finally { signOut(); closeDialog($("login")); $("message").textContent=""; }
};
function clearDownload(){
  $("results").textContent="";
  for(const url of downloads) URL.revokeObjectURL(url);
  downloads.length=0;
}
function addDownload(blob,name) {
  const link=document.createElement("a");
  link.href=URL.createObjectURL(blob);
  downloads.push(link.href);
  link.download=name;
  link.textContent="Download "+name;
  $("results").appendChild(link);
}
$("mediaOnly").addEventListener("change",clearDownload);
const options = document.querySelectorAll("#trim input:not(#files)");
options.forEach(input=>input.addEventListener("change",clearDownload));
$("files").onchange=()=>{
  const files=$("files").files;
  $("filename").textContent=files.length>1 ? files.length+" clips selected" : files.length ? files[0].name : "Choose a video or audio clip";
  clearDownload();
};
$("process").onclick=async ()=>{
  const files=Array.from($("files").files);
  const results=$("results");
  if(!files.length) { results.textContent="Choose a clip first."; return; }
  if(files.length>10 || files.reduce((sum,f)=>sum+f.size,0)>1024**3) {
    results.textContent="Choose up to 10 clips totaling at most 1 GiB."; return;
  }
  const body=new FormData();
  files.forEach(file=>body.append("clips",file));
  body.append("edge",document.querySelector("input[name=edge]:checked").value);
  body.append("embed",$("embed").checked);
  const split = $("split").checked;
  body.append("split",split);
  body.append("media_only",$("mediaOnly").checked);
  clearDownload();
  const enabled = [...options].filter(input=>!input.disabled);
  enabled.forEach(input=>input.disabled=true);
  $("process").disabled=$("files").disabled=$("mediaOnly").disabled=true;
  results.textContent="Uploading and finding the signal…";
  try {
    const response=await request("trim",body);
    if((response.headers.get("Content-Type")||"").startsWith("multipart/form-data")) {
      const media=(await response.formData()).getAll("clips");
      results.textContent="";
      for(const file of media) addDownload(file,file.name);
    } else {
      const name=decodeURIComponent(response.headers.get("X-FrameBell-Filename") || "framebell.zip");
      const blob=await response.blob();
      results.textContent="";
      addDownload(blob,name);
    }
  } catch(err) { results.textContent=err.message; }
  finally {
    enabled.forEach(input=>input.disabled=false);
    $("process").disabled=$("files").disabled=$("mediaOnly").disabled=false;
  }
};
setPlan(false);
window.addEventListener("pageshow",refresh);
