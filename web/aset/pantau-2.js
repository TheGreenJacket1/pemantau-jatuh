(() => {
  const nodes = document.querySelectorAll('main .kartu, main .card');
  if (!nodes.length || !('IntersectionObserver' in window) ||
      window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  const observer = new IntersectionObserver((entries, instance) => {
    for (const entry of entries) {
      if (entry.isIntersecting) {
        entry.target.classList.add('is-visible');
        instance.unobserve(entry.target);
      }
    }
  }, { threshold: 0.08 });
  nodes.forEach(node => {
    node.classList.add('reveal-on-scroll');
    observer.observe(node);
  });
})();

/* ---------- kamera langsung: opsi layar penuh ---------- */
(() => {
  const kartu = document.querySelector('.kartu-kamera');
  const tombol = document.getElementById('kamera-fullscreen');
  if (!kartu || !tombol) return;
  const req = kartu.requestFullscreen || kartu.webkitRequestFullscreen;
  const exit = document.exitFullscreen || document.webkitExitFullscreen;
  if (!req || !exit) { tombol.hidden = true; return; }
  const aktif = () => document.fullscreenElement === kartu || document.webkitFullscreenElement === kartu;
  const perbarui = () => {
    const on = aktif();
    tombol.setAttribute('aria-pressed', String(on));
    tombol.textContent = on ? 'Keluar layar penuh' : 'Layar penuh';
  };
  tombol.addEventListener('click', () => {
    try {
      if (aktif()) { const p = exit.call(document); if (p && p.catch) p.catch(() => {}); }
      else { const p = req.call(kartu); if (p && p.catch) p.catch(() => {}); }
    } catch (e) { /* pengguna membatalkan */ }
  });
  document.addEventListener('fullscreenchange', perbarui);
  document.addEventListener('webkitfullscreenchange', perbarui);
})();