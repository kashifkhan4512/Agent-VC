// Remembers the name typed into approval forms, confirms resets, and drives the slide presenter.
document.querySelectorAll('input[name=person]').forEach(i => {
  try { i.value ||= localStorage.getItem('person') || '' } catch {}
  i.addEventListener('change', () => { try { localStorage.setItem('person', i.value) } catch {} })
});
document.querySelectorAll('input[type=file][data-send]').forEach(i => i.addEventListener('change', () => i.files.length && i.form.submit()));
document.querySelectorAll('[data-open]').forEach(b => b.addEventListener('click', () => document.getElementById(b.dataset.open).click()));
document.querySelectorAll('[data-fill]').forEach(b => b.addEventListener('click', () => {
  for (const [k, v] of Object.entries(JSON.parse(b.dataset.fill))) b.form.elements[k].value = v;
}));
document.querySelectorAll('form[data-busy]').forEach(f => f.addEventListener('submit', () => {
  const b = f.querySelector('button.go'); if (b) { b.textContent = f.dataset.busy; setTimeout(() => b.disabled = true) }
}));
const slides = [...document.querySelectorAll('.stage .slide')];
if (slides.length) {
  let at = Math.max(0, Math.min(slides.length - 1, (parseInt(location.hash.slice(1)) || 1) - 1));
  const show = n => { at = Math.max(0, Math.min(slides.length - 1, n)); slides.forEach((s, i) => s.classList.toggle('on', i === at)); document.getElementById('pos').textContent = `${at + 1} / ${slides.length}`; history.replaceState(null, '', '#' + (at + 1)) };
  const full = () => document.fullscreenElement ? document.exitFullscreen() : document.documentElement.requestFullscreen();
  addEventListener('keydown', e => {
    if (e.key === 'Escape' && !document.fullscreenElement) { document.getElementById('close').click(); return }
    if (e.key === ' ' && e.target.matches('button,a')) return;
    const move = { ArrowRight: 1, PageDown: 1, ' ': 1, ArrowLeft: -1, PageUp: -1 }[e.key];
    if (move) { e.preventDefault(); show(at + move) } else if (e.key === 'Home') show(0); else if (e.key === 'End') show(slides.length - 1); else if (e.key === 'f') full()
  });
  document.getElementById('prev').onclick = () => show(at - 1);
  document.getElementById('next').onclick = () => show(at + 1);
  document.getElementById('full').onclick = full;
  let idle; // controls appear while the mouse moves, then get out of the way
  const wake = () => { document.body.classList.add('moving'); clearTimeout(idle); idle = setTimeout(() => document.body.classList.remove('moving'), 2200) };
  addEventListener('mousemove', wake); wake();
  show(at);
}
// Adding emails: drag and drop with progress, a live count of ticked emails, and the step-by-step Gmail guide.
document.body.classList.add('js');
const dropForm = document.getElementById('dropform');
if (dropForm) {
  const drop = document.getElementById('drop'), input = document.getElementById('files'), wait = document.getElementById('wait');
  const text = document.getElementById('waittext'), bar = document.getElementById('bar');
  const send = files => {
    if (!files.length) return;
    const data = new FormData(), x = new XMLHttpRequest();
    for (const f of files) data.append('files', f);
    drop.hidden = true; wait.hidden = false;
    x.upload.onprogress = e => { if (e.lengthComputable) bar.value = e.loaded / e.total * 100 };
    x.upload.onload = () => { text.textContent = 'Looking through your emails...'; bar.removeAttribute('value') };
    x.onload = () => { if (x.status < 400) location.href = x.responseURL; else fail('The app could not read that file. Please try again.') };
    x.onerror = () => fail('The app stopped answering. Check that its black window is still open, then try again.');
    x.open('POST', dropForm.action); x.send(data);
  };
  const fail = why => { wait.hidden = true; drop.hidden = false; drop.querySelector('b').textContent = why; input.value = '' };
  input.addEventListener('change', () => send(input.files));
  addEventListener('dragover', e => { e.preventDefault(); drop.classList.add('over') });
  addEventListener('dragleave', e => { if (!e.relatedTarget) drop.classList.remove('over') });
  addEventListener('drop', e => { e.preventDefault(); drop.classList.remove('over'); if (wait.hidden) send(e.dataTransfer.files) });
}
const choose = document.getElementById('choose');
if (choose) {
  const button = document.getElementById('readbtn'), find = document.getElementById('find');
  const count = () => { const n = choose.querySelectorAll('input[name=pick]:checked').length; button.disabled = !n; button.textContent = n ? `Read ${n} ${n === 1 ? 'email' : 'emails'}` : 'Tick an email to read' };
  choose.addEventListener('change', count); count();
  find?.addEventListener('input', () => find.closest('details').querySelectorAll('.mail').forEach(m => m.hidden = !m.dataset.find.includes(find.value.toLowerCase())));
  find?.addEventListener('keydown', e => { if (e.key === 'Enter') e.preventDefault() });
}
const ways = [...document.querySelectorAll('[data-way]')];
if (ways.length) {
  const pick = id => { ways.forEach(w => w.setAttribute('aria-selected', w.dataset.way === id)); document.querySelectorAll('.way').forEach(s => s.classList.toggle('on', s.id === id)) };
  ways.forEach(w => w.addEventListener('click', () => { pick(w.dataset.way); history.replaceState(null, '', '#' + w.dataset.way) }));
  const wanted = location.hash.slice(1); pick(ways.some(w => w.dataset.way === wanted) ? wanted : 'few');
}
document.querySelectorAll('[data-tick]').forEach(t => {
  try { t.checked = localStorage.getItem('step-' + t.id) === '1' } catch {}
  t.addEventListener('change', () => { try { localStorage.setItem('step-' + t.id, t.checked ? '1' : '0') } catch {} });
});

// Deal library: search, filters, sorting, layout, and picking deals to compare.
const panels = [...document.querySelectorAll('[data-panel]')];
if (panels.length) {
  const by = id => document.getElementById(id), picked = new Set();
  const keep = (k, v) => { try { localStorage.setItem(k, v) } catch {} }, kept = k => { try { return localStorage.getItem(k) } catch { return null } };
  const items = p => [...p.querySelectorAll('[data-deal]')];
  const order = new Map(items(panels[0]).map((x, i) => [x.dataset.deal, i]));
  const apply = () => {
    const words = by('q').value.toLowerCase().split(/\s+/).filter(Boolean), sector = by('fsector').value, rec = by('frec').value, sort = by('sort').value;
    let shown = 0;
    const ok = d => words.every(w => d.text.includes(w)) && (!sector || d.sector === sector) &&
      (!rec || (rec === 'STAR' ? d.star === '1' : rec === 'ALERT' ? d.alert !== '0' : rec === 'GO' ? ['good', 'care'].includes(d.answer) : rec === 'OPEN' ? d.answer.endsWith('-open') : rec === 'STOP' ? d.answer === 'stop' : d.rec === rec));
    const rank = (a, b) => sort === 'rank' ? order.get(a.dataset.deal) - order.get(b.dataset.deal) : sort === 'name' ? a.dataset.name.localeCompare(b.dataset.name) : b.dataset[sort] - a.dataset[sort];
    for (const p of panels) {
      const list = items(p); list.forEach(x => x.hidden = !ok(x.dataset));
      if (p.dataset.panel !== 'board') { shown = list.filter(x => !x.hidden).length; list.sort(rank).forEach(x => x.parentElement.append(x)) }
    }
    by('nothing').hidden = shown > 0;
  };
  ['q', 'fsector', 'frec', 'sort'].forEach(id => by(id).addEventListener('input', apply));
  const view = name => {
    panels.forEach(p => p.hidden = p.dataset.panel !== name);
    document.querySelectorAll('[data-view]').forEach(b => b.setAttribute('aria-pressed', b.dataset.view === name)); keep('view', name);
  };
  document.querySelectorAll('[data-view]').forEach(b => b.addEventListener('click', () => view(b.dataset.view)));
  if (['cards', 'table', 'board'].includes(kept('view'))) view(kept('view'));
  document.querySelectorAll('[data-pick]').forEach(c => c.addEventListener('change', () => {
    c.checked ? picked.add(c.dataset.pick) : picked.delete(c.dataset.pick);
    by('tray').hidden = picked.size < 1; by('traytext').textContent = picked.size === 1 ? 'Tick one more deal to compare' : `${picked.size} deals ticked`;
    by('traygo').hidden = picked.size < 2; by('traygo').href = '/compare?' + [...picked].slice(0, 5).map(i => 'c=' + i).join('&');
  }));
}
// Slides open in a viewer over the page, with arrow keys.
const viewer = document.getElementById('viewer');
if (viewer) {
  const img = document.getElementById('viewimg'), title = document.getElementById('viewertitle');
  const box = document.getElementById('viewbox'); let doc = 0, page = 1, last = 999, mark = null;
  const turn = n => { if (n < 1 || n > last) return; page = n; img.src = `/doc/${doc}/page/${n}.jpg?w=1400`; img.alt = `Slide ${n}`; title.textContent = `${viewer.dataset.name}, slide ${n}`; box.hidden = !(mark && mark.page === n); if (!box.hidden) { const [a, b, c, d] = mark.at; box.style.cssText = `left:${a * 100}%;top:${b * 100}%;width:${(c - a) * 100}%;height:${(d - b) * 100}%` } };
  img.addEventListener('error', () => { if (page > 1) { last = page - 1; turn(last) } });
  document.addEventListener('click', e => {
    const a = e.target.closest('[data-slide]'); if (!a || e.ctrlKey || e.metaKey) return;
    e.preventDefault(); doc = a.dataset.doc; last = 999; viewer.dataset.name = a.dataset.title; mark = a.dataset.box ? { page: +a.dataset.slide, at: a.dataset.box.split(',').map(Number) } : null; turn(+a.dataset.slide); viewer.showModal();
  });
  document.getElementById('viewprev').onclick = () => turn(page - 1);
  document.getElementById('viewnext').onclick = () => turn(page + 1);
  viewer.addEventListener('keydown', e => { if (e.key === 'ArrowRight') turn(page + 1); if (e.key === 'ArrowLeft') turn(page - 1) });
  viewer.addEventListener('click', e => { if (e.target === viewer) viewer.close() });
}
// Progress while decks are read.
const readingBox = document.getElementById('reading');
if (readingBox) {
  const rows = [...readingBox.children];
  const tick = async () => {
    let s; try { s = await (await fetch(readingBox.dataset.url)).json() } catch { return setTimeout(tick, 3000) }
    s.items.forEach((i, n) => {
      const r = rows[n], bar = r.querySelector('progress'); if (!r) return;
      r.querySelector('b').textContent = i.company || i.name; bar.max = i.pages || 1; bar.value = i.state === 'done' ? bar.max : i.page;
      r.querySelector('.state').textContent = i.text || (i.state === 'reading' ? (i.pages ? `Slide ${i.page} of ${i.pages}${i.picture ? ', a picture, takes a few seconds' : ''}` : 'Opening') : 'Waiting');
      r.querySelector('.state').classList.toggle('bad', i.state === 'failed');
      const open = r.querySelector('.open');
      if (i.state === 'done' && i.company_id && !open.firstElementChild) { const a = document.createElement('a'); a.className = 'btn'; a.href = `/company/${i.company_id}/overview`; a.textContent = 'See report'; open.append(a) }
    });
    if (s.finished) document.getElementById('readtitle').textContent = 'Finished reading'; else setTimeout(tick, 900);
  };
  tick();
}

// Hints: point at, or tab to, anything with a data-tip.
const tip = document.createElement('div'); tip.id = 'tip'; tip.hidden = true; tip.setAttribute('role', 'tooltip'); document.body.append(tip);
const placeTip = (x, y) => { const w = tip.offsetWidth, h = tip.offsetHeight; tip.style.left = Math.max(8, Math.min(x + 14, innerWidth - w - 8)) + 'px'; tip.style.top = (y + h + 26 > innerHeight ? y - h - 12 : y + 18) + 'px' };
const tipFor = e => e.target.closest?.('[data-tip]');
addEventListener('pointermove', e => { const t = tipFor(e); tip.hidden = !t; if (t) { tip.textContent = t.dataset.tip; placeTip(e.clientX, e.clientY) } });
addEventListener('focusin', e => { const t = tipFor(e); if (t) { tip.textContent = t.dataset.tip; tip.hidden = false; const r = t.getBoundingClientRect(); placeTip(r.left, r.bottom - 8) } });
addEventListener('focusout', () => tip.hidden = true); addEventListener('scroll', () => tip.hidden = true, true);
// Larger text, printing and copying.
const bigger = document.getElementById('bigger');
if (bigger) {
  const size = on => { document.documentElement.classList.toggle('large', on); bigger.setAttribute('aria-pressed', on) };
  try { size(localStorage.getItem('large') === '1') } catch {}
  bigger.onclick = () => { const on = !document.documentElement.classList.contains('large'); size(on); try { localStorage.setItem('large', on ? '1' : '0') } catch {} };
}
document.querySelectorAll('[data-print]').forEach(b => b.onclick = () => print());
addEventListener('beforeprint', () => document.querySelectorAll('details.fold').forEach(d => d.open = true));
document.querySelectorAll('[data-copy]').forEach(b => b.onclick = async () => {
  const text = [...document.getElementById(b.dataset.copy).children].map((x, i) => `${i + 1}. ${x.textContent.trim()}`).join('\n');
  try { await navigator.clipboard.writeText(text); b.textContent = 'Copied' } catch { b.textContent = 'Select the list and copy it' }
});
// The search bar: suggestions while typing, arrow keys to choose, Ctrl+K or / to reach it.
const seek = document.getElementById('seek');
if (seek) {
  const input = document.getElementById('seekq'), list = document.getElementById('seeklist'), scope = seek.elements.in;
  let at = -1, turn = 0, wait;
  const close = () => { list.hidden = true; at = -1; input.setAttribute('aria-expanded', false) };
  const choose = n => { const all = [...list.children]; if (!all.length) return; at = (n + all.length) % all.length; all.forEach((x, i) => x.setAttribute('aria-selected', i === at)) };
  const full = () => `/search?q=${encodeURIComponent(input.value)}${scope && scope.value !== '0' ? '&in=' + scope.value : ''}`;
  const look = async () => {
    const mine = ++turn, q = input.value.trim(); if (q.length < 2) return close();
    let found; try { found = await (await fetch(`/find?q=${encodeURIComponent(q)}&in=${scope ? scope.value : 0}`)).json() } catch { return }
    if (mine !== turn || document.activeElement !== input) return;
    list.innerHTML = '';
    for (const f of found) { const a = document.createElement('a'); a.href = f.link || full(); a.setAttribute('role', 'option'); a.innerHTML = '<small></small><b></b><span></span>'; a.children[0].textContent = f.kind; a.children[1].textContent = f.title; a.children[2].innerHTML = f.html; list.append(a) }
    const all = document.createElement('a'); all.href = full(); all.setAttribute('role', 'option'); all.innerHTML = '<small>All results</small><b></b>'; all.children[1].textContent = q; list.append(all);
    list.hidden = false; at = -1; input.setAttribute('aria-expanded', true);
  };
  input.addEventListener('input', () => { clearTimeout(wait); wait = setTimeout(look, 90) });
  scope?.addEventListener('change', () => { input.placeholder = scope.value === '0' ? 'Search every deck, figure and note' : `Search or ask about ${scope.selectedOptions[0].text}`; input.focus(); look() });
  input.addEventListener('keydown', e => {
    if (list.hidden) return;
    if (e.key === 'ArrowDown') { e.preventDefault(); choose(at + 1) } else if (e.key === 'ArrowUp') { e.preventDefault(); choose(at - 1) } else if (e.key === 'Escape') { e.preventDefault(); close() } else if (e.key === 'Enter' && at >= 0) { e.preventDefault(); list.children[at].click() }
  });
  addEventListener('pointerdown', e => { if (!e.target.closest('.top')) close() });
  addEventListener('keydown', e => { if ((e.key === 'k' && (e.ctrlKey || e.metaKey)) || (e.key === '/' && !e.target.closest('input,textarea,select'))) { e.preventDefault(); input.focus(); input.select() } });
}
document.querySelector('.oneslide.here')?.scrollIntoView({ block: 'center' });
const written = document.getElementById('written');
if (written) fetch(written.dataset.url).then(r => r.json()).then(d => {
  written.innerHTML = '';
  const p = document.createElement('p'); p.textContent = d.text || d.problem; written.append(p);
  if (!d.text) return p.className = 'dim';
  const s = document.createElement('small'); s.textContent = 'Written by your model from: '; written.append(s);
  d.sources.forEach((x, i) => { const n = document.createElement(x.link ? 'a' : 'span'); if (x.link) n.href = x.link; n.textContent = `${i ? ' · ' : ''}${x.title}`; s.append(n) });
}).catch(() => written.remove());
document.querySelectorAll('[data-filter]').forEach(b => b.onclick = () => {
  const f = document.getElementById('frec'), on = b.getAttribute('aria-pressed') !== 'true';
  document.querySelectorAll('[data-filter]').forEach(x => x.setAttribute('aria-pressed', x === b && on)); f.value = on ? b.dataset.filter : ''; f.dispatchEvent(new Event('input'));
});
document.getElementById('findslide')?.addEventListener('input', e => document.querySelectorAll('.oneslide').forEach(s => s.hidden = !s.dataset.find.includes(e.target.value.toLowerCase())));
// What if: sliders ask the model on this computer and redraw the answer.
const what = document.getElementById('whatif');
if (what) {
  const inputs = [...what.querySelectorAll('input[type=range]')], out = k => what.querySelector(`[data-out=${k}]`), bar = out('verdict').textContent.trim().split(' ').pop();
  const label = i => { const u = i.dataset.unit, v = +i.value; i.previousElementSibling.textContent = u === '%' ? `${Math.round(v)}%` : u === 'x' ? `${v.toFixed(1)}x` : `₹${v.toLocaleString('en-IN', { maximumFractionDigits: v < 100 ? 1 : 0 })}${u}` };
  let wait, turn = 0;
  const run = async () => {
    const mine = ++turn, moved = inputs.filter(i => Math.abs(i.value - i.dataset.start) > i.step * 0.6);
    const r = await fetch(`${what.dataset.url}?${new URLSearchParams(moved.map(i => [i.name, i.value]))}`), d = await r.json();
    if (mine !== turn || d.error) return;
    for (const k of ['back', 'irr', 'ours', 'exit']) out(k).textContent = d[k];
    out('verdict').textContent = `${d.clears ? 'Clears our bar of' : 'Below our bar of'} ${bar}`; out('verdict').className = d.clears ? 'ok' : 'bad';
    document.getElementById('whatbars').innerHTML = d.bars;
  };
  inputs.forEach(i => i.addEventListener('input', () => { label(i); clearTimeout(wait); wait = setTimeout(run, 60) }));
  document.getElementById('resetwhat').onclick = () => { inputs.forEach(i => { i.value = i.dataset.start; label(i) }); run() };
}
