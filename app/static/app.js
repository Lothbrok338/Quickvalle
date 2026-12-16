/* QuickValle · JS mínimo, sin dependencias. */
const QV = (() => {
  const csrf = () => document.querySelector('meta[name="csrf"]')?.content || '';
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => [...r.querySelectorAll(s)];

  function toast(msg, tipo = '') {
    const t = document.createElement('div');
    t.className = 'toast ' + tipo;
    t.textContent = msg;
    $('#toasts').appendChild(t);
    setTimeout(() => t.remove(), tipo === 'bad' ? 7000 : 3800);
  }

  async function api(url, body, method = 'POST') {
    const r = await fetch(url, {
      method, headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf(), Accept: 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body), credentials: 'same-origin',
    });
    let j = {};
    try { j = await r.json(); } catch (_) { /* respuesta no JSON */ }
    if (!r.ok || j.ok === false) throw new Error(j.error || j.detail || 'Error ' + r.status);
    return j;
  }

  /* ---- shell: selectores de sede/período, tema, menú ---- */
  function shell() {
    $$('select[data-param]').forEach(sel => sel.addEventListener('change', () => {
      const u = new URL(location.href);
      u.searchParams.set(sel.dataset.param, sel.value);
      u.searchParams.delete('id'); u.searchParams.delete('pag');
      location.href = u;
    }));
    $('#theme')?.addEventListener('click', () => {
      const n = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
      document.documentElement.dataset.theme = n;
      try { localStorage.setItem('qv-theme', n); } catch (_) { /* sin almacenamiento */ }
    });
    $('#menu')?.addEventListener('click', () => document.body.classList.toggle('nav-open'));
    document.addEventListener('click', e => {
      if (document.body.classList.contains('nav-open') && !e.target.closest('#side') && !e.target.closest('#menu'))
        document.body.classList.remove('nav-open');
    });
  }

  /* ---- cargar archivos ---- */
  function initUpload() {
    const drop = $('#drop'), input = $('#file'), box = $('#resultados'), lista = $('#lista');
    if (!drop) return;
    ['dragenter', 'dragover'].forEach(ev => drop.addEventListener(ev, e => { e.preventDefault(); drop.classList.add('over'); }));
    ['dragleave', 'drop'].forEach(ev => drop.addEventListener(ev, e => { e.preventDefault(); drop.classList.remove('over'); }));
    drop.addEventListener('drop', e => subir([...e.dataTransfer.files]));
    input.addEventListener('change', () => { subir([...input.files]); input.value = ''; });

    async function subir(files) {
      if (!files.length) return;
      box.style.display = '';
      const wait = document.createElement('div');
      wait.className = 'res load';
      wait.innerHTML = '<div class="ico"><svg class="i spin" viewBox="0 0 24 24"><path d="M21 12a9 9 0 1 1-6.2-8.55"/></svg></div>' +
        '<div><b>Procesando ' + files.length + ' archivo' + (files.length > 1 ? 's' : '') + '…</b><div class="meta">Reconociendo, guardando y conciliando</div></div>';
      lista.prepend(wait);
      const fd = new FormData();
      files.forEach(f => fd.append('archivos', f, f.name));
      try {
        const r = await fetch('/api/cargar', { method: 'POST', headers: { 'X-CSRF-Token': csrf() }, body: fd, credentials: 'same-origin' });
        const j = await r.json();
        if (!r.ok) throw new Error(j.error || 'Error ' + r.status);
        wait.remove();
        j.resultados.slice().reverse().forEach(x => lista.insertAdjacentHTML('afterbegin', x.html));
        const ok = j.resultados.filter(x => x.ok).length;
        toast(ok + ' de ' + j.resultados.length + ' archivos procesados', ok === j.resultados.length ? 'ok' : 'bad');
      } catch (err) {
        wait.remove();
        toast(err.message, 'bad');
      }
    }
  }

  /* ---- revisar ---- */
  function initRevisar() {
    const cont = $('#detalle'), items = $('#items');
    if (!cont) return;
    const lista = () => $$('.rv-item', items);
    const actual = () => $('.rv-item.on', items);

    async function abrir(a, push = true) {
      lista().forEach(x => x.classList.toggle('on', x === a));
      a.scrollIntoView({ block: 'nearest' });
      try {
        const r = await fetch('/revisar/' + a.dataset.id + '/detalle', { credentials: 'same-origin' });
        if (!r.ok) throw new Error('No se pudo cargar el caso');
        cont.innerHTML = await r.text();
        if (push) history.replaceState(null, '', a.getAttribute('href'));
        enlazar();
      } catch (e) { toast(e.message, 'bad'); }
    }

    items.addEventListener('click', e => {
      const a = e.target.closest('.rv-item');
      if (a) { e.preventDefault(); abrir(a); }
    });

    function siguienteTras(a) {
      const todos = lista(), i = todos.indexOf(a);
      return todos[i + 1] || todos[i - 1] || null;
    }

    async function resolver(url, body, msg) {
      const a = actual();
      try {
        await api(url, body);
        toast(msg, 'ok');
        const sig = siguienteTras(a);
        a.remove();
        const n = lista().length;
        $$('.seg .on .badge').forEach(b => b.textContent = n);
        const nav = $('.nav .badge'); if (nav) { const v = Math.max(0, (parseInt(nav.textContent) || 1) - 1); v ? nav.textContent = v : nav.remove(); }
        if (sig) abrir(sig); else location.reload();
      } catch (e) { toast(e.message, 'bad'); }
    }

    function enlazar() {
      const det = $('#det');
      if (!det) return;
      const fid = det.dataset.fid;
      $$('.cand input', det).forEach(r => r.addEventListener('change', () =>
        $$('.cand', det).forEach(c => c.classList.toggle('sel', c.contains(r) && r.checked))));
      $('#btn-confirmar')?.addEventListener('click', () => confirmar(fid));
      $('#btn-excluir-abrir')?.addEventListener('click', () => abrirExcluir());
      $('#btn-excluir')?.addEventListener('click', () => excluir(fid));
      $('#nota')?.addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); excluir(fid); } });
    }
    function confirmar(fid) {
      const r = $('#det input[name=mov]:checked');
      if (!r) return toast('Elige un movimiento', 'bad');
      resolver('/api/facturas/' + fid + '/confirmar', { mov_id: +r.value }, 'Confirmado');
    }
    function abrirExcluir() {
      const b = $('#excluir-box'); if (!b) return;
      b.style.display = 'flex'; $('#nota').focus();
    }
    function excluir(fid) {
      const nota = ($('#nota')?.value || '').trim();
      if (nota.length < 5) return toast('Escribe una justificación (mín. 5 caracteres)', 'bad');
      resolver('/api/facturas/' + fid + '/excluir', { nota }, 'Excluida del cruce');
    }

    document.addEventListener('keydown', e => {
      if (e.target.matches('input[type=text], input:not([type]), textarea, select')) return;
      const todos = lista(), i = todos.indexOf(actual());
      if (e.key === 'ArrowDown' || e.key === 'j') { e.preventDefault(); todos[Math.min(i + 1, todos.length - 1)] && abrir(todos[Math.min(i + 1, todos.length - 1)]); }
      else if (e.key === 'ArrowUp' || e.key === 'k') { e.preventDefault(); todos[Math.max(i - 1, 0)] && abrir(todos[Math.max(i - 1, 0)]); }
      else if (e.key === 'Enter') { const d = $('#det'); if (d && $('#btn-confirmar')) { e.preventDefault(); confirmar(d.dataset.fid); } }
      else if (e.key === 'e' || e.key === 'E') { if ($('#btn-excluir-abrir')) { e.preventDefault(); abrirExcluir(); } }
    });
    enlazar();
  }

  /* ---- tarjetas ---- */
  function initTarjetas() {
    $$('.sede-sel').forEach(sel => sel.addEventListener('change', async () => {
      if (!sel.value) return;
      const tr = sel.closest('tr');
      try {
        await api('/api/atc/' + tr.dataset.tid + '/sede', { sede_id: +sel.value });
        toast('Transacción asignada', 'ok');
        tr.remove();
      } catch (e) { toast(e.message, 'bad'); }
    }));
  }

  /* ---- asientos ---- */
  function initAsientos(per) {
    $$('.gen').forEach(b => b.addEventListener('click', async () => {
      b.disabled = true;
      try {
        const j = await api('/api/asientos', { tipo: b.dataset.tipo, sede_id: b.dataset.sede ? +b.dataset.sede : null,
          periodo: per, reemitir: !!$('#reemitir')?.checked });
        toast('Generado: ' + j.archivos.map(a => a.nombre).join(', '), 'ok');
        setTimeout(() => location.reload(), 900);
      } catch (e) { toast(e.message, 'bad'); b.disabled = false; }
    }));
  }

  document.addEventListener('DOMContentLoaded', shell);
  return { toast, api, initUpload, initRevisar, initTarjetas, initAsientos };
})();
