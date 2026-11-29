/* Retro device behaviour: key sounds, VU meter, typing ghost, prompt routing, booking status, event tabs.
   Everything degrades gracefully: pages work with no JS, and motion/sound are optional. */
(() => {
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));
  const reduced = matchMedia('(prefers-reduced-motion: reduce)').matches;
  const locked = document.body.dataset.sound === 'off'; // staff pages are always silent
  let soundOn = !locked && (localStorage.getItem('sound') || 'on') === 'on';

  /* ------------------------------- sound ------------------------------- */
  let A = null;
  function audio() {
    if (A) return A;
    const Ctx = window.AudioContext || window.webkitAudioContext;
    if (!Ctx) return null;
    const ctx = new Ctx();
    const noise = ctx.createBuffer(1, ctx.sampleRate * 2, ctx.sampleRate);
    const ch = noise.getChannelData(0);
    for (let i = 0; i < ch.length; i++) ch[i] = Math.random() * 2 - 1;
    const out = ctx.createGain(); out.gain.value = 0.7; out.connect(ctx.destination);
    return (A = { ctx, out, noise });
  }
  function burst(a, t, hz, q, peak, dur, type = 'bandpass') {
    const s = a.ctx.createBufferSource(); s.buffer = a.noise;
    const f = a.ctx.createBiquadFilter(); f.type = type; f.frequency.value = hz; f.Q.value = q;
    const g = a.ctx.createGain();
    g.gain.setValueAtTime(0.0001, t); g.gain.exponentialRampToValueAtTime(peak, t + 0.002); g.gain.exponentialRampToValueAtTime(0.0001, t + dur);
    s.connect(f).connect(g).connect(a.out); s.start(t, Math.random() * 1.5); s.stop(t + dur + 0.02);
  }
  function tone(a, t, f0, f1, peak, dur, type = 'sine') {
    const o = a.ctx.createOscillator(); o.type = type; o.frequency.setValueAtTime(f0, t);
    if (f1 !== f0) o.frequency.exponentialRampToValueAtTime(f1, t + dur);
    const g = a.ctx.createGain();
    g.gain.setValueAtTime(0.0001, t); g.gain.exponentialRampToValueAtTime(peak, t + 0.003); g.gain.exponentialRampToValueAtTime(0.0001, t + dur);
    o.connect(g).connect(a.out); o.start(t); o.stop(t + dur + 0.02);
  }
  const SFX = {
    key(a) { const t = a.ctx.currentTime; burst(a, t, 2400 + Math.random() * 1400, 1.4, 0.16, 0.03); tone(a, t, 190, 95, 0.05, 0.04); },
    thunk(a) { const t = a.ctx.currentTime; burst(a, t, 900, 0.7, 0.3, 0.09, 'lowpass'); tone(a, t, 150, 60, 0.22, 0.14); },
    modem(a, dur) {
      const t = a.ctx.currentTime + 0.06;
      const lp = a.ctx.createBiquadFilter(); lp.type = 'lowpass'; lp.frequency.value = 3200; lp.connect(a.out);
      const o = a.ctx.createOscillator(); o.type = 'square';
      const g = a.ctx.createGain();
      g.gain.setValueAtTime(0.0001, t); g.gain.exponentialRampToValueAtTime(0.035, t + 0.01);
      g.gain.setValueAtTime(0.035, t + dur - 0.05); g.gain.exponentialRampToValueAtTime(0.0001, t + dur);
      o.connect(g).connect(lp);
      o.frequency.setValueAtTime(2100, t); o.frequency.setValueAtTime(1300, t + 0.12); o.frequency.setValueAtTime(2100, t + 0.2);
      const tones = [1070, 1270, 2025, 2225, 1650, 1850];
      for (let x = t + 0.28; x < t + dur; x += 0.03) o.frequency.setValueAtTime(tones[Math.floor(Math.random() * tones.length)], x);
      o.start(t); o.stop(t + dur + 0.02);
    },
  };
  function play(name, dur = 1) {
    if (!soundOn) return;
    try { const a = audio(); if (!a) return; if (a.ctx.state === 'suspended') a.ctx.resume(); SFX[name](a, dur); } catch { /* sound is optional */ }
  }

  /* ----------------------------- VU meter ------------------------------ */
  let level = 0, raf = null;
  const bars = () => $$('.device .vu i');
  function paint() { const b = bars(); b.forEach((el, i) => { el.style.opacity = i < Math.round(level * b.length) ? '1' : '.16'; }); }
  function bump(amt = 0.32) {
    level = Math.min(1, level + amt);
    if (reduced) return paint();
    if (raf == null) {
      const tick = () => { level *= 0.9; if (level < 0.02) level = 0; paint(); raf = level > 0 ? requestAnimationFrame(tick) : null; };
      raf = requestAnimationFrame(tick);
    }
  }
  const setStatus = (txt) => $$('.st-text').forEach((e) => { e.textContent = txt; });
  // The strip is decorative (aria-hidden); only meaningful events go to this polite live region.
  const announce = (msg) => { const a = $('#announce'); if (a) { a.textContent = ''; setTimeout(() => { a.textContent = msg; }, 50); } };
  const armed = (on) => $$('.device').forEach((d) => d.classList.toggle('armed', on));

  // keystrokes and key presses anywhere on a device
  document.addEventListener('keydown', (e) => {
    if (!e.target.closest || !e.target.closest('.crt')) return;
    if (e.key.length === 1 || e.key === 'Backspace' || e.key === 'Enter') { play('key'); bump(); }
  });
  document.addEventListener('click', (e) => { if (e.target.closest('.key')) play('key'); });
  $$('.crt').forEach((c) => c.addEventListener('pointerdown', (e) => {
    const f = $('textarea, input', c);
    if (f && e.target === c) { e.preventDefault(); f.focus(); }
  }));

  // sound toggle
  const tog = $('#sound-toggle');
  if (tog) {
    if (locked) tog.hidden = true;
    const draw = () => { tog.textContent = soundOn ? 'Sound on' : 'Sound off'; tog.setAttribute('aria-pressed', String(soundOn)); };
    draw();
    tog.addEventListener('click', () => { soundOn = !soundOn; localStorage.setItem('sound', soundOn ? 'on' : 'off'); draw(); if (soundOn) play('key'); });
  }

  /* ------------------------- typing ghost prompts ------------------------ */
  const ghost = $('.ghost[data-ghost]');
  const ta = $('#prompt');
  if (ghost && ta) {
    const prompts = JSON.parse(ghost.dataset.ghost);
    const sync = () => ghost.classList.toggle('hide', ta.value.length > 0);
    ta.addEventListener('input', sync);
    if (reduced) {
      let i = 0; ghost.textContent = prompts[0];
      setInterval(() => { i = (i + 1) % prompts.length; ghost.textContent = prompts[i]; }, 4000);
    } else {
      let i = 0, n = 0, dir = 1, t;
      const step = () => {
        const p = prompts[i];
        if (dir === 1) {
          n++; ghost.textContent = p.slice(0, n);
          if (n >= p.length) { dir = -1; t = setTimeout(step, 2000); return; }
          t = setTimeout(step, 34 + Math.random() * 55);
        } else {
          n = Math.max(0, n - 2); ghost.textContent = p.slice(0, n);
          if (n <= 0) { dir = 1; i = (i + 1) % prompts.length; t = setTimeout(step, 380); return; }
          t = setTimeout(step, 16);
        }
      };
      t = setTimeout(step, 600);
    }

    // auto-grow
    const grow = () => { ta.style.height = 'auto'; ta.style.height = Math.min(220, Math.max(72, ta.scrollHeight)) + 'px'; };
    ta.addEventListener('input', () => { grow(); armed(ta.value.trim().length > 0); setStatus(ta.value ? 'INPUT ' + String(ta.value.length).padStart(3, '0') : 'READY'); });

    // suggestion keys type themselves onto the screen
    let fill = null;
    const typeIn = (text) => {
      clearTimeout(fill);
      if (reduced) { ta.value = text; ta.dispatchEvent(new Event('input')); ta.focus(); return; }
      let n = 0;
      const tick = () => {
        n = Math.min(text.length, n + 2); ta.value = text.slice(0, n); ta.dispatchEvent(new Event('input')); bump(0.18);
        if (n % 6 === 0) play('key');
        if (n < text.length) fill = setTimeout(tick, 18); else ta.focus();
      };
      tick();
    };
    ta.addEventListener('input', () => {}, { passive: true });
    $$('.sug').forEach((b) => b.addEventListener('click', () => typeIn(b.dataset.text)));
    document.addEventListener('keydown', (e) => {
      const m = /^F([1-4])$/.exec(e.key);
      if (m) { const b = $$('.sug')[+m[1] - 1]; if (b) { e.preventDefault(); b.click(); } }
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); ta.focus(); }
    });

    // route free text to a screen
    const route = (txt) => {
      const s = txt.toLowerCase().trim();
      if (/^(register|sign me up|sign up|book|reserve|join)\b/.test(s)) return '/register';
      if (/\b(schedule|agenda|programme?|speakers?|what time|when)\b/.test(s)) return '/event#schedule';
      if (/\b(where|venue|location|map|address|directions?)\b/.test(s)) return '/event#venue';
      if (/\b(tickets?|price|cost|how much)\b/.test(s)) return '/event#tickets';
      if (/\b(event|details?|info|about|date)\b/.test(s)) return '/event';
      return '/register';
    };
    const form = $('#prompt-form');
    form.addEventListener('submit', (e) => {
      e.preventDefault();
      const dest = route(ta.value);
      play('thunk');
      if (reduced) { location.href = dest; return; }
      announce('Opening the next page'); play('modem', 0.9); setStatus('TRANSMIT'); $('.status').classList.add('sending'); $('.device').classList.add('sending');
      setTimeout(() => { location.href = dest; }, 900);
    });
    ta.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); form.requestSubmit(); }
    });
    if (location.hash === '#focus') ta.focus();
  }

  /* ----------------------------- booking form ---------------------------- */
  const reg = $('#reg');
  if (reg) {
    const fields = $$('input[type=text], input[type=email], input[type=tel]', reg).filter((i) => i.name !== 'website');
    const recount = () => {
      const n = fields.filter((i) => i.value.trim()).length;
      const c = $('#consent');
      setStatus(`INPUT ${n}/${fields.length}`); armed(n === fields.length && (!c || c.checked));
    };
    fields.forEach((i) => i.addEventListener('input', () => {
      i.closest('.line').classList.remove('bad');
      const e = $('#' + i.id + '-err'); if (e) e.remove();
      recount();
    }));
    const consent = $('#consent');
    // Enter (the phone keyboard's Next/Go key) moves to the next line instead of submitting half a form.
    fields.forEach((input, idx) => input.addEventListener('keydown', (e) => {
      if (e.key !== 'Enter' || e.isComposing) return;
      if (idx < fields.length - 1) { e.preventDefault(); fields[idx + 1].focus(); }
      else if (consent && !consent.checked) { e.preventDefault(); consent.focus(); }
    }));
    // After a failed submit the page reloads at the top: jump to the first problem.
    const firstBad = $('.line.bad input, .consent.bad input', reg);
    if (firstBad) { firstBad.focus(); firstBad.scrollIntoView({ block: 'center', behavior: reduced ? 'auto' : 'smooth' }); }
    if (consent) consent.addEventListener('change', () => {
      const e = $('#consent-err'); if (e) e.remove();
      consent.closest('.consent').classList.remove('bad'); recount();
    });
    recount();
    const submitBtn = $('button[type=submit]', reg);
    let sent = false;
    // Back/forward cache can restore the page with the button still disabled.
    addEventListener('pageshow', () => { sent = false; if (submitBtn) submitBtn.disabled = false; });
    reg.addEventListener('submit', (e) => {
      if (sent) { e.preventDefault(); return; } // ignore double clicks and repeated Enter
      sent = true;
      announce('Submitting your registration');
      if (reduced || 'instant' in reg.dataset) { if (submitBtn) setTimeout(() => { submitBtn.disabled = true; }); return; }
      e.preventDefault();
      play('thunk'); play('modem', 1.1);
      setStatus('TRANSMIT'); $('.status').classList.add('sending'); $('.device').classList.add('sending');
      if (submitBtn) { submitBtn.classList.add('down'); submitBtn.disabled = true; }
      setTimeout(() => reg.submit(), 1100);
    });
  }

  /* ------------------------------ event tabs ----------------------------- */
  const tabs = $$('.slot[role=tab]');
  if (tabs.length) {
    const select = (tab, focus) => {
      tabs.forEach((t) => { const on = t === tab; t.setAttribute('aria-selected', String(on)); t.tabIndex = on ? 0 : -1; $('#' + t.getAttribute('aria-controls')).hidden = !on; });
      const idx = tabs.indexOf(tab) + 1;
      setStatus(`ITEM ${idx}/${tabs.length}`);
      const row = tab.parentElement; // centre the selected coin inside the (horizontally scrolling) row only
      row.scrollTo({ left: tab.offsetLeft - (row.clientWidth - tab.offsetWidth) / 2, behavior: reduced ? 'auto' : 'smooth' });
      if (focus) tab.focus();
      play('key'); bump(0.4);
      history.replaceState(null, '', '#' + tab.dataset.key);
    };
    tabs.forEach((t, i) => {
      t.addEventListener('click', () => select(t));
      t.addEventListener('keydown', (e) => {
        const k = e.key; let j = null;
        if (k === 'ArrowRight') j = (i + 1) % tabs.length; else if (k === 'ArrowLeft') j = (i - 1 + tabs.length) % tabs.length;
        else if (k === 'Home') j = 0; else if (k === 'End') j = tabs.length - 1;
        if (j !== null) { e.preventDefault(); select(tabs[j], true); }
      });
    });
    const start = tabs.find((t) => '#' + t.dataset.key === location.hash) || tabs[0];
    select(start);
  }

  // Print button on the ticket page (inline handlers are blocked by the CSP).
  const printBtn = $('#print-btn');
  if (printBtn) printBtn.addEventListener('click', () => window.print());

  window.Device = { play, bump, setStatus };
})();
