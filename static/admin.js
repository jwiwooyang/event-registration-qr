(() => {
  const tbl = document.getElementById('tbl');
  document.getElementById('filter').addEventListener('input', (e) => {
    const q = e.target.value.toLowerCase();
    tbl.querySelectorAll('tbody tr[data-code]').forEach((r) => { r.hidden = !r.textContent.toLowerCase().includes(q); });
  });

  const CONFIRM = {
    delete: 'Delete this attendee? Their ticket stops working and this cannot be undone.',
    undo: 'Undo this check-in?',
  };

  tbl.addEventListener('click', async (e) => {
    const b = e.target.closest('button[data-act]');
    if (!b) return;
    const row = b.closest('tr'), code = row.dataset.code, act = b.dataset.act;
    if (CONFIRM[act] && !confirm(CONFIRM[act])) return;
    b.disabled = true;
    let res;
    try {
      res = await fetch('/api/' + act, {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ code }),
      });
    } catch { b.textContent = 'Offline'; b.disabled = false; return; }
    if (res.status === 401) { location.href = '/login?next=/admin'; return; }
    if (act === 'resend') {
      const d = await res.json().catch(() => ({}));
      b.textContent = res.status === 429 ? 'Wait 30s'
        : res.ok && d.email_status !== 'failed' ? (d.email_status === 'pending' ? 'Queued ✓' : 'Sent ✓') : 'Failed';
      setTimeout(() => { b.textContent = 'Resend'; b.disabled = false; }, 4000);
      return;
    }
    if (!res.ok && act !== 'checkin') { b.textContent = 'Failed'; b.disabled = false; return; }
    location.reload();
  });
})();
