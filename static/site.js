(() => {
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => [...r.querySelectorAll(s)];
  const rm = matchMedia('(prefers-reduced-motion:reduce)').matches;
  const fine = matchMedia('(pointer:fine)').matches;
  const hasGsap = typeof window.gsap !== 'undefined';
  const hasST = typeof window.ScrollTrigger !== 'undefined';
  const hasLenis = typeof window.Lenis !== 'undefined';
  const csrfToken = $('meta[name="csrf-token"]')?.getAttribute('content') || '';

  if (hasGsap && hasST) {
    gsap.registerPlugin(ScrollTrigger);
  }

  /* smooth scroll */
  let lenis;
  if (!rm && hasLenis && hasGsap && hasST) {
    lenis = new Lenis({ lerp: 0.1 });
    lenis.on('scroll', ScrollTrigger.update);
    gsap.ticker.add((t) => lenis.raf(t * 1000));
    gsap.ticker.lagSmoothing(0);
  }

  const closeMenu = () => {
    document.body.classList.remove('menu');
    $('#menu')?.setAttribute('aria-expanded', 'false');
  };
  $('#menu')?.addEventListener('click', () => {
    const o = document.body.classList.toggle('menu');
    $('#menu')?.setAttribute('aria-expanded', String(o));
  });
  addEventListener('keydown', (e) => { if (e.key === 'Escape') closeMenu(); });
  $$('a[href^="#"]').forEach((a) => a.addEventListener('click', (e) => {
    const id = a.getAttribute('href');
    if (!id || id.length < 2 || !$(id)) return;
    e.preventDefault();
    closeMenu();
    if (lenis) lenis.scrollTo(id, { offset: -8 });
    else $(id).scrollIntoView({ behavior: rm ? 'auto' : 'smooth' });
  }));

  /* text splitting */
  $$('[data-split]').forEach((el) => {
    const t = el.textContent;
    el.setAttribute('aria-label', t);
    el.innerHTML = t.split(' ')
      .map((w) => `<span class="wd" aria-hidden="true">${[...w].map((c) => `<span class="ch">${c}</span>`).join('')}</span>`)
      .join(' ');
  });
  const lead = $('#lead');
  if (lead) {
    lead.innerHTML = lead.textContent.split(' ').map((w) => `<span class="sw">${w}</span>`).join(' ');
  }

  /* custom cursor and magnetic buttons */
  if (fine && !rm && hasGsap) {
    document.body.classList.add('cc');
    const cx = gsap.quickTo('#cur', 'x', { duration: 0.1 });
    const cy = gsap.quickTo('#cur', 'y', { duration: 0.1 });
    const rx = gsap.quickTo('#ring', 'x', { duration: 0.45, ease: 'power3' });
    const ry = gsap.quickTo('#ring', 'y', { duration: 0.45, ease: 'power3' });
    addEventListener('pointermove', (e) => { cx(e.clientX); cy(e.clientY); rx(e.clientX); ry(e.clientY); });
    document.addEventListener('pointerover', (e) => $('#ring')?.classList.toggle('h', !!e.target.closest('a,button,input,textarea')));
    $$('.mag').forEach((b) => {
      const x = gsap.quickTo(b, 'x', { duration: 0.5, ease: 'power3' });
      const y = gsap.quickTo(b, 'y', { duration: 0.5, ease: 'power3' });
      b.addEventListener('pointermove', (e) => {
        const r = b.getBoundingClientRect();
        x((e.clientX - r.left - r.width / 2) * 0.3);
        y((e.clientY - r.top - r.height / 2) * 0.4);
      });
      b.addEventListener('pointerleave', () => { x(0); y(0); });
    });
  }

  /* loader and hero intro */
  function intro() {
    if (!hasGsap) return;
    const tl = gsap.timeline({ defaults: { ease: 'power4.out' } });
    tl.from('.ch', { yPercent: 115, duration: 1.1, stagger: 0.03 })
      .from('#hero .kick,.sub,.cta .btn', { y: 30, opacity: 0, duration: 0.9, stagger: 0.1 }, '-=.8')
      .from('.dr', { strokeDashoffset: 1, duration: 2, stagger: 0.12, ease: 'power2.inOut' }, '-=1.2')
      .from('.scroll', { opacity: 0, duration: 0.8 }, '-=.6');
  }
  if (rm || !hasGsap) {
    $('#loader')?.remove();
  } else {
    const o = { v: 0 };
    gsap.timeline()
      .to(o, { v: 100, duration: 1.1, ease: 'power2.inOut', onUpdate: () => { if ($('#ld')) $('#ld').textContent = Math.round(o.v); } })
      .to('#loader', { yPercent: -100, duration: 0.85, ease: 'power4.inOut', onStart: intro })
      .set('#loader', { display: 'none' });
  }

  if (!rm && hasGsap && hasST) {
    const L = [['.l1', 14], ['.l2', 26], ['.l3', -18]];
    $('#hero')?.addEventListener('pointermove', (e) => {
      const px = e.clientX / innerWidth - 0.5;
      const py = e.clientY / innerHeight - 0.5;
      L.forEach(([s, d]) => gsap.to(s, { x: px * d, y: py * d, duration: 1, ease: 'power2.out' }));
    });
    gsap.to('.art', { yPercent: 18, ease: 'none', scrollTrigger: { trigger: '#hero', start: 'top top', scrub: true } });
    gsap.to('#hero .wrap', { yPercent: -10, opacity: 0.2, ease: 'none', scrollTrigger: { trigger: '#hero', start: '60% top', end: 'bottom top', scrub: true } });

    gsap.utils.toArray('[data-reveal]').forEach((el) =>
      gsap.from(el, { y: 44, opacity: 0, duration: 1, ease: 'power3.out', scrollTrigger: { trigger: el, start: 'top 88%', once: true } })
    );
    gsap.fromTo('.sw', { opacity: 0.14 }, { opacity: 1, stagger: 0.12, ease: 'none', scrollTrigger: { trigger: '#lead', start: 'top 80%', end: 'bottom 45%', scrub: true } });

    gsap.matchMedia().add('(min-width:821px)', () => {
      const t = $('#track');
      if (!t) return;
      const d = () => t.scrollWidth - innerWidth;
      gsap.to(t, { x: () => -d(), ease: 'none', scrollTrigger: { trigger: '#feat', pin: true, scrub: 1, end: () => '+=' + d(), invalidateOnRefresh: true } });
      gsap.from('.panel h2', { yPercent: 30, opacity: 0.3, stagger: 0.2, ease: 'none', scrollTrigger: { trigger: '#feat', start: 'top 60%', end: 'top top', scrub: true } });
    });

    gsap.to('#pline', { scaleY: 1, ease: 'none', scrollTrigger: { trigger: '.steps', start: 'top 70%', end: 'bottom 60%', scrub: true } });
  } else {
    const pline = $('#pline');
    if (pline) pline.style.transform = 'scaleY(1)';
  }

  /* counters */
  $$('.num').forEach((n) => {
    const to = +n.dataset.to;
    if (rm || !hasGsap || !hasST) {
      n.textContent = String(to);
      return;
    }
    const o = { v: 0 };
    const run = () => gsap.to(o, { v: to, duration: 1.6, ease: 'power2.out', onUpdate: () => { n.textContent = Math.round(o.v); } });
    ScrollTrigger.create({ trigger: n, start: 'top 90%', once: true, onEnter: run });
  });

  /* framing demo */
  const D = [
    { t: 'Council approves a <mark>strong</mark> step toward <mark>cleaner</mark> transport as residents <mark>welcome</mark> the plan.', p: 0.8, n: 'Positive wording outweighs negative: estimated Supportive, high signal balance.' },
    { t: 'Council votes 7 to 4 to approve the Blue Line tram expansion on Tuesday.', p: 0, n: 'Few signal words either way: estimated Neutral, moderate signal balance.' },
    { t: 'Council approves tram despite <mark class="c">warnings</mark> over rising <mark class="c">cost</mark> and <mark class="c">delay</mark>.', p: -0.8, n: 'Negative wording outweighs positive: estimated Critical, high signal balance.' },
  ];
  function show(k, instant) {
    const d = D[k];
    const el = $('#dtext');
    if (!d || !el) return;
    $$('.tabs button').forEach((b, i) => b.setAttribute('aria-selected', String(i === k)));
    const set = () => { el.innerHTML = d.t; $('#dnote').textContent = d.n; };
    const x = (d.p + 1) * 50;
    if (rm || instant || !hasGsap) {
      set();
      if ($('#knob')) $('#knob').style.left = x + '%';
      return;
    }
    gsap.timeline().to(el, { opacity: 0, y: -10, duration: 0.2, onComplete: set }).to(el, { opacity: 1, y: 0, duration: 0.4 });
    gsap.to('#knob', { left: x + '%', duration: 0.8, ease: 'elastic.out(1,.6)' });
  }
  $$('.tabs button').forEach((b, i) => {
    b.addEventListener('click', () => show(i));
    b.addEventListener('keydown', (e) => {
      if (e.key === 'ArrowRight' || e.key === 'ArrowLeft') {
        const n = (i + (e.key === 'ArrowRight' ? 1 : 2)) % 3;
        show(n);
        $$('.tabs button')[n].focus();
      }
    });
  });
  show(0, true);

  /* FAQ accordion */
  const fq = (q, open) => {
    const b = $('button', q);
    const a = $('.ans', q);
    if (!b || !a) return;
    b.setAttribute('aria-expanded', String(open));
    if (hasGsap && !rm) {
      gsap.to(a, { height: open ? 'auto' : 0, duration: 0.5, ease: 'power3.inOut', onComplete: () => { if (hasST) ScrollTrigger.refresh(); } });
    } else {
      a.style.height = open ? 'auto' : '0px';
    }
  };
  $$('.fq').forEach((q) => $('button', q)?.addEventListener('click', () => {
    const o = $('button', q).getAttribute('aria-expanded') === 'true';
    $$('.fq').forEach((x) => { if (x !== q && $('button', x).getAttribute('aria-expanded') === 'true') fq(x, false); });
    fq(q, !o);
  }));

  /* contact form */
  $('#cf')?.addEventListener('submit', async (e) => {
    e.preventDefault();
    const f = e.target;
    const s = $('#cs');
    const b = $('button', f);
    if (!f.checkValidity()) { f.reportValidity(); return; }
    b.disabled = true;
    s.className = '';
    s.textContent = 'Sending...';
    try {
      const r = await fetch('/api/contact', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-CSRF-Token': csrfToken,
        },
        body: JSON.stringify(Object.fromEntries(new FormData(f))),
      });
      if (!r.ok) throw new Error('Request failed');
      s.className = 'ok';
      s.textContent = 'Thanks, your message was saved.';
      f.reset();
    } catch {
      s.className = 'er';
      s.textContent = 'Could not send. Please check your inputs and try again.';
    }
    b.disabled = false;
  });
})();
