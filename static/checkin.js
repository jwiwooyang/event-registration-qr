(() => {
  const $ = (id) => document.getElementById(id);
  const video = $('video'), canvas = $('canvas'), ctx = canvas.getContext('2d', { willReadFrequently: true });
  const result = $('result'), manual = $('manual');
  let stream = null, scanning = false, lastCode = '', lastAt = 0;
  manual.focus({ preventScroll: true }); // ready for a USB/Bluetooth barcode scanner

  const ICONS = { ok: '✓', duplicate: '!', invalid: '✕' };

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

  async function checkIn(code) {
    code = code.trim().toUpperCase();
    if (!code) return;
    try {
      const res = await fetch('/api/checkin', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ code }),
      });
      if (res.status === 401) { location.href = '/login?next=/checkin'; return; }
      const d = await res.json();
      updateStats(d);
      if (d.status === 'ok') show('ok', 'Checked in', `${d.name} · ${d.organization}`);
      else if (d.status === 'duplicate')
        show('duplicate', 'Already checked in', `${d.name} at ${new Date(d.checked_in_at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}`);
      else show('invalid', 'Ticket not found', `“${code.slice(0, 24)}” isn't a registered ticket.`);
      if (navigator.vibrate) navigator.vibrate(d.status === 'ok' ? 60 : [80, 60, 80]);
    } catch {
      show('invalid', 'Network error', 'Could not reach the server. Try again.');
    }
  }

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
    $('off').hidden = false; $('off').innerHTML = 'Camera is off.<br>Tap “Start camera” to scan tickets.';
    $('cam-btn').textContent = 'Start camera';
  }

  $('cam-btn').addEventListener('click', () => (scanning ? stopCamera() : startCamera()));
})();
