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
