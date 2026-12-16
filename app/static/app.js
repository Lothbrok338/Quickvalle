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

    function exito(j, ok) {
      const box = $('#exito'), s = j.siguiente, total = j.resultados.length;
      if (!ok) { box.style.display = 'none'; return; }
      const todo = ok === total;
      const partes = [];
      if (s.revisar) partes.push('<b>' + s.revisar + '</b> por revisar');
      if (s.sin_match) partes.push('<b>' + s.sin_match + '</b> sin match');
      if (s.pendiente) partes.push('<b>' + s.pendiente + '</b> esperando banco');
      if (s.listos) partes.push('<b>' + s.listos + '</b> listas para SAP');
      const hay = s.hay_que_revisar;
      box.className = 'exito';
      box.style.display = '';
      box.innerHTML = '<div class="ico"><svg class="i lg" viewBox="0 0 24 24"><path d="M20 6 9 17l-5-5"/></svg></div>' +
        '<div><b class="t">' + (todo ? 'Cargado correctamente' : ok + ' de ' + total + ' archivos cargados') + '</b>' +
        '<span>' + (partes.length ? partes.join(' · ') : 'Todo conciliado') + '</span></div>' +
        '<div class="go"><a class="btn primary" href="' + s.url + '">' + (hay ? 'Ir a revisar ahora' : 'Ir al panel') +
        ' <svg class="i sm" viewBox="0 0 24 24"><path d="M5 12h14"/><path d="m12 5 7 7-7 7"/></svg></a>' +
        (hay ? '<a class="btn" href="/panel">Ver panel</a>' : '') + '</div>';
      box.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    }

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
        exito(j, ok);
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
      $$('[data-reasignar]', det).forEach(b => b.addEventListener('click', ev => { ev.preventDefault(); ev.stopPropagation();
        if (!confirm('¿Quitarle este movimiento a ' + b.dataset.de + ' y asignarlo a esta factura?\n\nLa otra factura vuelve al cruce y se evalúa de nuevo. Queda registrado.')) return;
        resolver('/api/facturas/' + fid + '/reasignar', { mov_id: +b.dataset.reasignar }, 'Movimiento reasignado'); }));
      $('#btn-deshacer')?.addEventListener('click', () => resolver('/api/facturas/' + fid + '/reabrir', undefined, 'Decisión deshecha: vuelve al cruce'));
      $('#nota')?.addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); excluir(fid); } });
    }
    function confirmar(fid) {
      const r = $('#det input[name=mov]:checked');
      if (!r) return toast('Elige un movimiento', 'bad');
      resolver('/api/facturas/' + fid + '/confirmar', { mov_id: +r.value }, 'Confirmado');
    }
    function abrirExcluir() {
      const b = $('#excluir-box'); if (!b) return;
      b.style.display = 'block'; $('#nota').focus();
    }
    function excluir(fid) {
      const nota = ($('#nota')?.value || '').trim();
      if (nota.length < 5) return toast('Escribe una nota (mín. 5 caracteres)', 'bad');
      resolver('/api/facturas/' + fid + '/excluir', { nota, motivo: $('#seg-motivo')?.value || 'OTRO', dias: +($('#seg-dias')?.value || 3) },
        'Pasada a seguimiento');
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

  function initTarjetasSede() {
    $$('[data-mia]').forEach(b => b.addEventListener('click', async () => {
      const tr = b.closest('tr');
      b.disabled = true;
      try {
        await api('/api/atc/' + tr.dataset.tid + '/sede', { sede_id: b.dataset.mia ? +b.dataset.mia : null });
        toast(b.dataset.mia ? 'Transacción asignada a tu sede' : 'Transacción liberada', 'ok');
        setTimeout(() => location.reload(), 500);
      } catch (e) { toast(e.message, 'bad'); b.disabled = false; }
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

  function initDeshacer() {
    $$('.deshacer').forEach(b => b.addEventListener('click', async () => {
      if (!confirm('¿Deshacer esta decisión? La factura vuelve al cruce y el sistema la evalúa de nuevo.')) return;
      b.disabled = true;
      try { await api('/api/facturas/' + b.dataset.fid + '/reabrir'); toast('Decisión deshecha', 'ok'); setTimeout(() => location.reload(), 600); }
      catch (e) { toast(e.message, 'bad'); b.disabled = false; }
    }));
  }

  function initLiberar() {
    $$('.liberar').forEach(b => b.addEventListener('click', async () => {
      if (!confirm('¿Liberar el movimiento del banco de esta factura? Queda libre para que otra sede lo use y esta factura vuelve al cruce sin ese movimiento.')) return;
      b.disabled = true;
      try { await api('/api/facturas/' + b.dataset.fid + '/liberar', {}); toast('Movimiento liberado', 'ok'); setTimeout(() => location.reload(), 600); }
      catch (e) { toast(e.message, 'bad'); b.disabled = false; }
    }));
  }

  function initSeguimiento() {
    $$('.seg-card').forEach(card => {
      const sid = card.dataset.sid;
      $$('[data-abrir]', card).forEach(b => b.addEventListener('click', () => {
        const f = $('[data-form="' + b.dataset.abrir + '"]', card);
        f.style.display = f.style.display === 'none' ? 'flex' : 'none';
        f.querySelector('input,select')?.focus();
      }));
      $$('[data-guardar]', card).forEach(b => b.addEventListener('click', async () => {
        const f = $('[data-form="' + b.dataset.guardar + '"]', card);
        const v = k => f.querySelector('[data-f="' + k + '"]')?.value || '';
        try {
          if (b.dataset.guardar === 'nota') await api('/api/seguimiento/' + sid + '/nota', { texto: v('texto'), vence: v('vence') });
          else await api('/api/seguimiento/' + sid + '/resolver', { resolucion: v('resolucion'), nota: v('nota') });
          toast('Guardado', 'ok'); setTimeout(() => location.reload(), 500);
        } catch (e) { toast(e.message, 'bad'); }
      }));
    });
  }

  function initArchivos() {
    $$('tr[data-aid]').forEach(tr => {
      const aid = tr.dataset.aid, nombre = tr.querySelector('b')?.textContent || 'archivo';
      const input = $('[data-reemplazo]', tr);
      const textoImpacto = i => {
        let t = i.elimina ? 'Se quitarán ' + i.elimina + ' ' + i.etiqueta + '.' : '';
        if (i.reinician) t += (t ? '\n' : '') + i.reinician + (i.tipo === 'BCP' || i.tipo === 'BNB' ? ' facturas conciliadas con esos movimientos volverán a pendiente.' : ' ' + i.etiqueta + ' se reiniciarán.');
        if (i.manuales) t += '\nSe perderán ' + i.manuales + ' decisiones hechas a mano (confirmaciones o seguimientos).';
        if (i.seguimientos) t += '\nSe borrarán ' + i.seguimientos + ' seguimientos.';
        return t || 'No hay datos que quitar.';
      };
      async function previo() {
        const j = await api('/api/archivos/' + aid + '/impacto', undefined, 'GET');
        if (j.impacto.bloqueado) throw new Error(j.impacto.motivo + '. No se puede cambiar este archivo.');
        return j.impacto;
      }
      $('[data-accion="eliminar"]', tr)?.addEventListener('click', async e => {
        const b = e.currentTarget; b.disabled = true;
        try {
          const i = await previo();
          if (!confirm('¿Eliminar «' + nombre + '»?\n\n' + textoImpacto(i) + '\n\nEsta acción queda registrada.')) { b.disabled = false; return; }
          await api('/api/archivos/' + aid + '/eliminar', {});
          toast('Archivo eliminado', 'ok'); setTimeout(() => location.reload(), 700);
        } catch (err) { toast(err.message, 'bad'); b.disabled = false; }
      });
      $('[data-accion="reemplazar"]', tr)?.addEventListener('click', async e => {
        const b = e.currentTarget; b.disabled = true;
        try { await previo(); input.click(); } catch (err) { toast(err.message, 'bad'); }
        b.disabled = false;
      });
      input?.addEventListener('change', async () => {
        const f = input.files[0]; if (!f) return;
        try {
          const i = await previo();
          if (!confirm('Reemplazar «' + nombre + '» por «' + f.name + '»\n\nPrimero se quitará lo anterior:\n' + textoImpacto(i) + '\n\nLuego se carga el archivo nuevo. Si el nuevo falla, no cambia nada.')) { input.value = ''; return; }
          const fd = new FormData(); fd.append('archivo', f, f.name);
          const r = await fetch('/api/archivos/' + aid + '/reemplazar', { method: 'POST', headers: { 'X-CSRF-Token': csrf() }, body: fd, credentials: 'same-origin' });
          const j = await r.json();
          if (!r.ok || j.ok === false) throw new Error(j.error || 'Error ' + r.status);
          $('#resultado-reemplazo').innerHTML = '<div class="card"><div class="hd"><h2>Archivo reemplazado</h2></div>' + j.html + '</div>';
          toast('Archivo reemplazado correctamente', 'ok'); setTimeout(() => location.reload(), 2500);
        } catch (err) { toast(err.message, 'bad'); }
        input.value = '';
      });
    });
  }

  document.addEventListener('DOMContentLoaded', shell);
  return { toast, api, initUpload, initRevisar, initTarjetas, initTarjetasSede, initAsientos, initDeshacer, initLiberar, initSeguimiento, initArchivos };
})();
