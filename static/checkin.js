(() => {
  const $ = (id) => document.getElementById(id);
  const video = $('video'), canvas = $('canvas'), ctx = canvas.getContext('2d', { willReadFrequently: true });
  const result = $('result'), manual = $('manual');
  let stream = null, scanning = false, lastCode = '', lastAt = 0, syncing = false, lastOk = null;
  const undoBtn = $('undo-last');
  manual.focus({ preventScroll: true }); // ready for a USB/Bluetooth barcode scanner

  const ICONS = { ok: '✓', duplicate: '!', invalid: '✕' };
  const QKEY = 'checkin-queue';

  function show(kind, title, line) {
    result.className = 'crt result ' + kind;
    result.innerHTML = '';
    const icon = Object.assign(document.createElement('div'), { className: 'icon', textContent: ICONS[kind] || '>_' });
    const h = Object.assign(document.createElement('h3'), { textContent: title });
    const p = Object.assign(document.createElement('p'), { textContent: line });
    result.append(icon, h, p);
  }

  function updateStats(d) {
    if (d.total === undefined) return;
    $('s-in').textContent = d.checked_in;
    $('s-total').textContent = d.total;
    $('s-left').textContent = d.total - d.checked_in;
  }

  /* ---- offline queue: scans made without a connection are kept and sent later ---- */
  const getQ = () => { try { return JSON.parse(localStorage.getItem(QKEY) || '[]'); } catch { return []; } };
  const setQ = (q) => { localStorage.setItem(QKEY, JSON.stringify(q)); renderQ(); };
  function renderQ() {
    const n = getQ().length;
    if (window.Device) Device.setStatus(n ? `QUEUED ${n}` : 'READY');
    $('queue-note').hidden = n === 0;
    $('queue-note').textContent = n ? `${n} scan${n === 1 ? '' : 's'} saved offline. They sync automatically when the connection returns.` : '';
  }

  const post = (code, at) => fetch('/api/checkin', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(at ? { code, at } : { code }),
  });

  async function sync() {
    if (syncing) return;
    let q = getQ();
    if (!q.length) return;
    syncing = true;
    let ok = 0, dup = 0, bad = 0;
    try {
      while (q.length) {
        const item = q[0];
        const res = await post(item.code, item.at);
        if (res.status === 401) { location.href = '/login?next=/checkin'; return; }
        if (res.status >= 500) break; // try again later
        const d = await res.json().catch(() => ({}));
        updateStats(d);
        if (d.status === 'ok') ok++; else if (d.status === 'duplicate') dup++; else bad++;
        q = q.slice(1); setQ(q);
      }
    } catch { /* still offline: keep the rest queued */ }
    finally { syncing = false; }
    if (ok + dup + bad) {
      const parts = [`${ok} checked in`];
      if (dup) parts.push(`${dup} already in`);
      if (bad) parts.push(`${bad} not found`);
      show(bad ? 'duplicate' : 'ok', 'Offline scans synced', parts.join(', '));
    }
  }

  async function checkIn(code) {
    code = code.trim().toUpperCase();
    if (!code) return;
    let res;
    try {
      res = await post(code);
    } catch {
      // No connection. Keep the scan so nobody is turned away, and sync later.
      const q = getQ();
      if (!q.some((x) => x.code === code)) setQ([...q, { code, at: new Date().toISOString() }]);
      show('duplicate', 'Saved offline', `${code.slice(0, 24)} will be checked when you are back online. Not verified yet.`);
      return;
    }
    if (res.status === 401) { location.href = '/login?next=/checkin'; return; }
    const d = await res.json().catch(() => null);
    if (!d) { show('invalid', 'Server error', 'Something went wrong. Try again.'); return; }
    updateStats(d);
    lastOk = d.status === 'ok' ? { code, name: d.name } : null;
    undoBtn.hidden = !lastOk;
    if (lastOk) undoBtn.textContent = `Undo check-in for ${d.name}`;
    if (d.status === 'ok') show('ok', 'Checked in', `${d.name} · ${d.organization}`);
    else if (d.status === 'duplicate')
      show('duplicate', 'Already checked in', `${d.name} at ${new Date(d.checked_in_at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}`);
    else show('invalid', 'Ticket not found', `“${code.slice(0, 24)}” isn't a registered ticket.`);
    if (navigator.vibrate) navigator.vibrate(d.status === 'ok' ? 60 : [80, 60, 80]);
  }

  // One tap to take back a scan that was a mistake (wrong person, double scan of the wrong ticket).
  undoBtn.addEventListener('click', async () => {
    if (!lastOk) return;
    const { code, name } = lastOk;
    undoBtn.disabled = true;
    try {
      const res = await fetch('/api/undo', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ code }),
      });
      if (res.status === 401) { location.href = '/login?next=/checkin'; return; }
      const d = await res.json();
      if (!res.ok) { show('invalid', 'Could not undo', d.message || 'Try again.'); return; }
      updateStats(d);
      show('duplicate', 'Check-in undone', `${name} is back to expected.`);
      lastOk = null; undoBtn.hidden = true;
    } catch {
      show('invalid', 'Network error', 'Could not undo. Try again.');
    } finally { undoBtn.disabled = false; }
  });

  window.addEventListener('online', sync);
  setInterval(sync, 15000);
  renderQ();
  sync();

  $('manual-form').addEventListener('submit', (e) => {
    e.preventDefault();
    checkIn(manual.value);
    manual.value = '';
    manual.focus();
  });

  function tick() {
    if (!scanning) return;
    if (video.readyState === video.HAVE_ENOUGH_DATA) {
      const w = video.videoWidth, h = video.videoHeight;
      canvas.width = w; canvas.height = h;
      ctx.drawImage(video, 0, 0, w, h);
      const hit = jsQR(ctx.getImageData(0, 0, w, h).data, w, h, { inversionAttempts: 'dontInvert' });
      const t = Date.now();
      // Ignore the same code for 4s so one ticket isn't submitted repeatedly while held in view.
      if (hit && hit.data && (hit.data !== lastCode || t - lastAt > 4000)) {
        lastCode = hit.data; lastAt = t;
        checkIn(hit.data);
      }
    }
    requestAnimationFrame(tick);
  }

  async function startCamera() {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      $('off').textContent = 'Camera needs HTTPS (or localhost). Use the code field instead.';
      return;
    }
    try {
      stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: { ideal: 'environment' } }, audio: false });
    } catch {
      $('off').textContent = 'Camera access was blocked. Allow it in your browser settings.';
      return;
    }
    video.srcObject = stream; await video.play();
    $('off').hidden = true; scanning = true; $('cam-btn').textContent = 'Stop camera';
    requestAnimationFrame(tick);
  }

  function stopCamera() {
    scanning = false;
    if (stream) stream.getTracks().forEach((t) => t.stop());
    stream = null; video.srcObject = null;
    $('off').hidden = false; $('off').innerHTML = 'Camera is off.<br>Press START CAMERA to scan tickets.';
    $('cam-btn').textContent = 'Start camera';
  }

  $('cam-btn').addEventListener('click', () => (scanning ? stopCamera() : startCamera()));
})();
