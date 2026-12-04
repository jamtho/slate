(() => {
  const revision = Number(document.currentScript.dataset.revision);
  let checking = false;

  async function checkRevision() {
    if (checking || document.hidden) return;
    checking = true;
    try {
      const response = await fetch('/_slate/revision', { cache: 'no-store' });
      if (response.ok && await response.json() !== revision) location.reload();
    } catch {
      // A sleeping phone or a server restart can interrupt a check.
    } finally {
      checking = false;
    }
  }

  window.setInterval(checkRevision, 1500);
  document.addEventListener('visibilitychange', checkRevision);
  window.addEventListener('pageshow', checkRevision);
})();
