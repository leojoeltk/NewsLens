(() => {
  const rm = matchMedia('(prefers-reduced-motion:reduce)').matches;
  const root = document.documentElement;
  const gl = document.getElementById('glow');
  const cv = document.getElementById('fx');
  if (!cv || !gl) return;
  const ctx = cv.getContext('2d');
  let W, H, P = [], mx = -999, my = -999, color = '#59e3ff', n = 0;

  function size() {
    W = cv.width = innerWidth;
    H = cv.height = innerHeight;
    P = Array.from({ length: Math.min(90, (W * H / 15000) | 0) }, () => ({
      x: Math.random() * W,
      y: Math.random() * H,
      vx: (Math.random() - 0.5) * 0.35,
      vy: (Math.random() - 0.5) * 0.35,
    }));
  }
  function frame() {
    if (!(n++ % 60)) color = getComputedStyle(root).getPropertyValue('--acc').trim() || color;
    ctx.clearRect(0, 0, W, H);
    ctx.fillStyle = ctx.strokeStyle = color;
    for (const p of P) {
      p.x += p.vx;
      p.y += p.vy;
      if (p.x < 0 || p.x > W) p.vx *= -1;
      if (p.y < 0 || p.y > H) p.vy *= -1;
      ctx.globalAlpha = 0.7;
      ctx.beginPath();
      ctx.arc(p.x, p.y, 1.4, 0, 6.3);
      ctx.fill();
      for (const q of P) {
        const d = Math.hypot(p.x - q.x, p.y - q.y);
        if (d < 115) {
          ctx.globalAlpha = (1 - d / 115) * 0.28;
          ctx.beginPath();
          ctx.moveTo(p.x, p.y);
          ctx.lineTo(q.x, q.y);
          ctx.stroke();
        }
      }
      const m = Math.hypot(p.x - mx, p.y - my);
      if (m < 170) {
        ctx.globalAlpha = (1 - m / 170) * 0.6;
        ctx.beginPath();
        ctx.moveTo(p.x, p.y);
        ctx.lineTo(mx, my);
        ctx.stroke();
        p.x += (mx - p.x) * 0.004;
        p.y += (my - p.y) * 0.004;
      }
    }
    if (!rm && !document.hidden) requestAnimationFrame(frame);
  }
  size();
  addEventListener('resize', size);
  frame();
  document.addEventListener('visibilitychange', () => { if (!document.hidden && !rm) frame(); });

  let last = null;
  addEventListener('pointermove', (e) => {
    mx = e.clientX;
    my = e.clientY;
    gl.style.transform = `translate(${mx - 240}px,${my - 240}px)`;
    const c = e.target.closest && e.target.closest('.card');
    if (last && last !== c) {
      last.style.setProperty('--rx', '0deg');
      last.style.setProperty('--ry', '0deg');
    }
    last = c;
    if (!c) return;
    const r = c.getBoundingClientRect();
    const px = (e.clientX - r.left) / r.width;
    const py = (e.clientY - r.top) / r.height;
    const k = rm ? 0 : Math.min(5, 1400 / r.width);
    c.style.setProperty('--mx', px * 100 + '%');
    c.style.setProperty('--my', py * 100 + '%');
    c.style.setProperty('--ry', (px - 0.5) * k + 'deg');
    c.style.setProperty('--rx', (0.5 - py) * k + 'deg');
  });

  function count(el) {
    const t = el.firstChild;
    if (!t || t.nodeType !== 3) return;
    const m = /^(\d+)(.*)$/.exec(t.nodeValue);
    if (!m || rm) return;
    const to = +m[1];
    const suf = m[2];
    const t0 = performance.now();
    (function s(now) {
      const k = Math.min(1, (now - t0) / 900);
      const e = 1 - Math.pow(1 - k, 3);
      t.nodeValue = Math.round(to * e) + suf;
      if (k < 1) requestAnimationFrame(s);
    })(t0);
  }
  const seen = new WeakSet();
  new MutationObserver((ms) => ms.forEach((m) => m.addedNodes.forEach((x) => {
    if (x.nodeType !== 1) return;
    (x.matches('.big') ? [x] : [...x.querySelectorAll('.big')]).forEach((b) => {
      if (!seen.has(b)) { seen.add(b); count(b); }
    });
  }))).observe(document.body, { childList: true, subtree: true });
  document.querySelectorAll('.big').forEach((b) => { seen.add(b); count(b); });

  const h1 = document.querySelector('#v-home h1');
  if (h1) {
    h1.innerHTML = h1.textContent.split(' ').map((w, i) => `<span class="w" style="animation-delay:${i * 0.12}s">${w}</span>`).join(' ');
  }
})();
