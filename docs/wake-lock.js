// Keep the screen awake for one minute after the last user action.
(() => {
  if (!navigator.wakeLock || !navigator.wakeLock.request) return;

  let deadline = 0;
  let timer, lock;
  let pending = false;
  const active = () => document.visibilityState === "visible" && Date.now() < deadline;

  function release() {
    const current = lock;
    lock = null;
    if (current) current.release().catch(() => {});
  }

  async function update() {
    if (!active()) return release();
    if (pending || (lock && !lock.released)) return;
    pending = true;
    try {
      const current = await navigator.wakeLock.request("screen");
      lock = current;
      current.addEventListener("release", () => {
        if (lock === current) lock = null;
      }, {once:true});
      // The tab may have been hidden or the minute elapsed during the request.
      if (!active()) release();
    } catch (error) {
      // Power-saving settings can deny a request. Retry on the next interaction.
    } finally {
      pending = false;
    }
  }

  function interact(event) {
    if (!event.isTrusted) return;
    deadline = Date.now() + 60000;
    clearTimeout(timer);
    timer = setTimeout(() => {
      deadline = 0;
      release();
    }, 60000);
    update();
  }
  for (const type of ["pointerdown","pointerup","click","keydown","input","change","touchmove","wheel"]) {
    document.addEventListener(type, interact, {capture:true, passive:true});
  }
  document.addEventListener("visibilitychange", update);
  window.addEventListener("pagehide", release);
  window.addEventListener("pageshow", update);
})();
