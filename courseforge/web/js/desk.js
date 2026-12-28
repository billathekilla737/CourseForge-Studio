/* CourseForge Studio - the desk: what an instructor owes, across every class.

   Today, Paperwork, Reach out, Extensions, Announce, Settings. The screens that
   belong to one course are in deskcourse.js. Everything here is drawn from the
   last read of Canvas, which is on disk, and says how old that read is. */
(function () {
  'use strict';

  const body = () => $('#areaBody');
  const mem = { filter: 'all', job: null, note: '' };

  /* ------------------------------------------------------------- helpers */
  const plural = (n, one, many) => `${n} ${+n === 1 ? one : (many || one + 's')}`;
  const isoDay = d => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
  const asDate = iso => {
    const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(iso || ''));
    return m ? new Date(+m[1], +m[2] - 1, +m[3], 12) : new Date(iso);
  };
  function day(iso) {
    if (!iso) return '';
    const d = asDate(iso);
    return isNaN(d) ? String(iso) : fmtDay(d);
  }
  function addDays(iso, n) { const d = asDate(iso); d.setDate(d.getDate() + n); return isoDay(d); }
  function ago(iso) {
    if (!iso) return 'never';
    const m = Math.max(0, Math.round((Date.now() - new Date(iso)) / 60000));
    if (m < 2) return 'just now';
    if (m < 60) return m + ' minutes ago';
    if (m < 60 * 36) return plural(Math.round(m / 60), 'hour') + ' ago';
    return plural(Math.round(m / 1440), 'day') + ' ago';
  }
  const options = (rows, on, blank) => (blank == null ? '' : `<option value="">${esc(blank)}</option>`)
    + rows.map(([v, t]) => `<option value="${esc(v)}"${String(v) === String(on) ? ' selected' : ''}>${esc(t)}</option>`).join('');
  const field = (id, label, inner, hint) => `<div class="dkField"><label for="${id}">${esc(label)}</label>${inner}${
    hint ? `<p class="hint">${esc(hint)}</p>` : ''}</div>`;
  const said = err => setStatus(firstLine(err && err.message), 'err');
  const post = (path, data) => api(path, { body: data || {} });
  const file = (path, label, title) => `<a class="btn" href="/api/desk/${path}" download${title ? ` title="${esc(title)}"` : ''}>${esc(label)}</a>`;

  /* Open one of these screens: the shared area view, its heading, its actions. */
  function open(title, hint, actions) {
    showView('area');
    document.body.dataset.area = 'desk';
    if (!(S.route && S.route.courseId)) { crumbs([{ label: title }]); areaTabs([]); }
    $('#headerActions').innerHTML = '';
    areaHead(title, hint || '', actions || '');
    return pageGuard();
  }
  /* Buttons that need the page's data are drawn once it is here, never dead. */
  const acts = html => { $('#areaActions').innerHTML = html; };
  function broke(err, again) {
    body().replaceChildren(emptyState(firstLine(err.message) + ' Nothing was changed.', 'Try again', again));
  }

  /* ---------------------------------------------------- reading Canvas */
  /* One read at a time, shown as a line of text and never as a dialog: it only
     reads, and the page under it stays usable. */
  // A page opened before anything was read does the reading itself, once.
  async function firstRead(still, again, empty) {
    const ready = S.health && S.health.canvas && S.health.canvas.ok;
    if (!ready || mem.readOnce) { body().replaceChildren(emptyState(ready ? empty : 'Connect Canvas and this page fills in.')); return; }
    body().innerHTML = `<div class="dkFirst"><h2>Reading your classes for the first time</h2>
      <p>It only reads, and takes a minute or two.</p><p id="dkRead" role="status">${esc(mem.note || 'Reading Canvas…')}</p></div>`;
    let failed = null;
    if (mem.job) { try { await mem.job; } catch (err) { failed = err; } }
    else await sweep(null, (_got, err) => { failed = err || null; });
    if (!failed) mem.readOnce = true;
    if (!still()) return;
    if (failed) broke(failed, again); else again();
  }

  async function sweep(courseId, onDone) {
    if (mem.job) return mem.job;
    const say = t => { mem.note = t; const el = $('#dkRead'); if (el) el.textContent = t; };
    say('Reading Canvas…');
    mem.job = (async () => {
      try {
        const { job } = await post('/desk/sweep', courseId ? { course_id: String(courseId) } : {});
        for (let i = 0; job && i < 1200; i++) {
          const info = await api('/jobs/' + job);
          if (info.state === 'done') return info.result || {};
          if (info.state !== 'running' && info.state !== 'queued') throw new Error(info.error || 'The read stopped.');
          say(`Reading Canvas: ${info.message || 'working'}${info.total ? ` (${info.done || 0} of ${info.total})` : ''}`);
          await new Promise(r => setTimeout(r, 500));
        }
        throw new Error('Canvas took too long to answer.');
      } finally { mem.job = null; mem.note = ''; }
    })();
    try {
      const got = await mem.job;
      if (window.shell) await window.shell.refresh();
      if (onDone) onDone(got);
      return got;
    } catch (err) { say(''); said(err); if (onDone) onDone(null, err); return null; }
  }

  /* --------------------------------------------------------------- today */
  const GROUPS = [['now', 'Now', 'Overdue, or past the goal you set'], ['today', 'Today', ''], ['week', 'This week', '']];
  const SORTS = { people: ['same', 'mail', 'comment', 'care', 'follow'], grading: ['grade', 'check'], paperwork: ['duty'] };
  const KINDS = { duty: 'paperwork', same: 'inbox', mail: 'inbox', comment: 'inbox', grade: 'today', check: 'search', care: 'reach', follow: 'reach' };

  async function openToday() {
    const still = open(new Date().toLocaleDateString([], { weekday: 'long', month: 'long', day: 'numeric' }), '',
      '<span class="hint" id="dkRead" role="status"></span><button class="btn" id="dkAgain" type="button">Read Canvas again</button>');
    document.title = 'Today · CourseForge Studio';
    crumbs([{ label: 'Today' }]);
    const again = () => sweep('', () => { if (still()) openToday(); });
    $('#dkAgain').onclick = again;
    let d;
    try { d = await api('/desk/today'); } catch (err) { if (still()) broke(err, openToday); return; }
    if (!still()) return;
    if (window.shell) window.shell.adopt(d);
    $('#dkRead').textContent = mem.note || (d.at ? 'Canvas read ' + ago(d.at) : '');
    const ready = S.health && S.health.canvas && S.health.canvas.ok;
    if (!d.items || (d.never && !(d.items || []).length)) {
      body().innerHTML = `<div class="dkFirst"><h2>${ready ? 'Reading your classes for the first time' : 'Connect Canvas to start'}</h2>
        <p>${ready ? 'This looks at who is waiting on you, what needs grading and who has gone quiet, in every class this term. It only reads. The first time takes a minute or two, and after that this page opens at once.'
          : 'Once Canvas is connected, this page lists everything waiting on you across your classes.'}</p>
        <p>Dates the college sets don’t come from Canvas. <a href="#/paperwork">Add your paperwork</a> and it shows up here too.</p></div>`;
      if (ready && d.never) again();
      return;
    }
    if (d.stale && ready && !mem.job) again();
    drawToday(d);
  }

  function drawToday(d) {
    const shown = d.items.filter(i => mem.filter === 'all' || SORTS[mem.filter].includes(i.kind));
    const n = w => d.items.filter(i => i.when === w).length;
    const bits = [n('now') && plural(n('now'), 'thing') + ' waiting on you now', n('today') && `${n('today')} ${n('now') ? 'more ' : ''}for today`,
      n('week') && `${n('week')} later this week`].filter(Boolean);
    const chip = (id, label) => {
      const c = id === 'all' ? d.items.length : d.items.filter(i => SORTS[id].includes(i.kind)).length;
      return `<button class="chip" type="button" data-sort="${id}" aria-pressed="${mem.filter === id}">${label} ${c}</button>`;
    };
    body().innerHTML = `<p class="dkLead">${bits.length ? esc(bits.join(', ')) + '.' : 'Nothing is waiting on you right now.'}</p>
      ${(d.failed || []).length ? `<p class="dkWarn">Couldn’t read ${esc(d.failed.map(f => f.title || f.name || f).join(', '))}. What’s here for ${d.failed.length === 1 ? 'it' : 'them'} is from an earlier read.</p>` : ''}
      <div class="dkCols"><div>
        <div class="chips dkChips" role="group" aria-label="Show">${chip('all', 'Everything')}${chip('people', 'Students')}${chip('grading', 'Grading')}${chip('paperwork', 'Paperwork')}</div>
        ${GROUPS.map(([id, name, hint]) => {
          const rows = shown.filter(i => i.when === id);
          return rows.length ? `<section class="dkGroup ${id}"><h2>${name}${hint ? ` <span class="hint">${hint}</span>` : ''}</h2>
            <ul class="dkList">${rows.map(rowHtml).join('')}</ul></section>` : '';
        }).join('') || (d.items.length ? '<p class="hint">Nothing of that kind right now.</p>' : '')}
        ${(d.put_off || []).length ? `<details class="dkOff"><summary>${plural(d.put_off.length, 'thing')} put off</summary><ul class="dkList">${
          d.put_off.map(i => `<li class="dkRow"><span></span><div class="dkText"><b>${esc(i.title)}</b><p>${esc(i.why)}</p></div>
            <div class="dkActs"><button class="btn sm" type="button" data-back="${esc(i.id)}">Bring back</button></div></li>`).join('')}</ul></details>` : ''}
      </div><div class="dkSide">${coursesHtml(d.courses || [])}${aheadHtml(d.ahead || [])}</div></div>`;
    wireRows(body(), openToday);
    body().querySelectorAll('[data-sort]').forEach(b => { b.onclick = () => {
      mem.filter = b.dataset.sort; drawToday(d); const x = body().querySelector(`[data-sort="${mem.filter}"]`); if (x) x.focus(); }; });
  }

  function rowHtml(i) {
    const mark = i.kind === 'duty'
      ? `<button class="dkTick" type="button" data-done="${esc(i.id.slice(5))}" aria-label="Mark done: ${esc(i.title)}" title="Mark done"></button>`
      : `<span class="dkMark">${window.shell ? window.shell.icon(KINDS[i.kind]) : ''}</span>`;
    return `<li class="dkRow k-${esc(i.kind)}">${mark}
      <div class="dkText"><b>${esc(i.title)}</b><p>${i.course ? `<span class="dkCourse">${esc(i.course)}</span> ` : ''}${esc(i.why)}</p>
        ${i.threads ? `<details><summary>Read the ${i.threads.length} messages</summary><ul class="dkQuotes">${i.threads.map(t =>
          `<li><a href="#/inbox/${esc(t.id)}">${esc(t.name)}</a> ${esc(t.text)}</li>`).join('')}</ul></details>` : ''}</div>
      <div class="dkActs"><a class="btn sm" href="${esc(i.href)}" aria-label="${esc(i.label + ': ' + i.title)}">${esc(i.label)}</a>
        <details class="dkLater"><summary class="btn sm" aria-label="Put off: ${esc(i.title)}">Put off</summary>
          <div class="dkMenu">${[[1, 'Until tomorrow'], [3, 'For 3 days'], [7, 'For a week']].map(([n, t]) =>
            `<button type="button" data-off="${esc(i.id)}" data-days="${n}">${t}</button>`).join('')}</div></details></div></li>`;
  }
  function wireRows(host, again) {
    const act = (sel, fn) => host.querySelectorAll(sel).forEach(b => { b.onclick = async () => {
      b.disabled = true;
      try { await fn(b); again(); } catch (err) { b.disabled = false; said(err); }
    }; });
    act('[data-off]', b => post('/desk/hide', { id: b.dataset.off, days: +b.dataset.days }));
    act('[data-back]', b => post('/desk/hide', { id: b.dataset.back, back: true }));
    act('[data-done]', async b => {
      const got = await post(`/desk/duties/${encodeURIComponent(b.dataset.done)}/done`);
      setStatus(got.next ? 'done; the next one is ' + day(got.next.due) : 'done', 'ok');
    });
  }
  document.addEventListener('click', ev => {                    // one menu open at a time
    document.querySelectorAll('.dkLater[open]').forEach(d => { if (!d.contains(ev.target)) d.open = false; });
  });
  document.addEventListener('keydown', ev => {
    const d = ev.key === 'Escape' && document.querySelector('.dkLater[open]');
    if (d) { ev.preventDefault(); d.open = false; d.querySelector('summary').focus(); }
  }, true);

  function coursesHtml(rows) {
    if (!rows.length) return '';
    const cell = (n, href, words) => `<td class="num">${n ? `<a href="${href}" aria-label="${esc(n + ' ' + words)}">${n}</a>` : '<span class="dkNil">0</span>'}</td>`;
    return `<section class="dkCard"><h2>Your classes</h2><table class="dkTable tight"><thead><tr><th>Class</th><th class="num">To grade</th>
      <th class="num">Waiting</th><th class="num">Quiet</th><th class="num">Fix</th></tr></thead><tbody>${rows.map(c => `<tr>
        <td><a href="#/c/${esc(c.id)}">${esc(c.title)}</a><small>${esc([c.week, plural(c.students, 'student')].filter(Boolean).join(' · '))}</small></td>
        ${cell(c.to_grade, `#/c/${c.id}/grade`, 'to grade')}${cell(c.waiting, '#/inbox', 'waiting for an answer')}
        ${cell(c.reach, '#/reach', 'students to reach')}${cell(c.checks, `#/c/${c.id}/check`, 'things to fix in the gradebook')}</tr>`).join('')}</tbody></table></section>`;
  }
  function aheadHtml(rows) {
    const days = [...new Set(rows.map(r => r.day))];
    return `<section class="dkCard"><h2>The next 7 days</h2>${days.length ? days.map(d => `<h3>${esc(day(d))}</h3><ul class="dkAhead">${
      rows.filter(r => r.day === d).map(r => `<li class="${r.kind}">${r.kind === 'work'
        ? `<a href="#/c/${esc(r.course_id)}/a/${esc(r.assignment_id)}">${esc(r.title)}</a><small>${esc(r.course)} · ${r.in} of ${r.of} in</small>`
        : `<a href="#/paperwork/${esc(r.id)}">${esc(r.title)}</a><small>yours</small>`}</li>`).join('')}</ul>`).join('')
      : '<p class="hint">Nothing is due.</p>'}</section>`;
  }

  /* ----------------------------------------------------------- paperwork */
  async function openPaperwork(parts) {
    const still = open('Paperwork', 'What the college asks for besides teaching. Due items also show on Today.');
    const buttons = `<button class="btn" id="dpMail" type="button">From an email…</button>
       <button class="btn" id="dpStart" type="button">Usual list for the term…</button>
       ${file('duties/calendar.ics', 'Calendar file', 'Open it in Outlook or Google Calendar')}
       <button class="btn primary" id="dpNew" type="button">Add something</button>`;
    const again = id => openPaperwork(id ? [id] : []);
    let d;
    try { d = await api('/desk/duties'); } catch (err) { if (still()) broke(err, () => again()); return; }
    if (!still()) return;
    acts(buttons);
    $('#dpNew').onclick = () => editDuty(null, d, again);
    $('#dpMail').onclick = () => fromMail(d, again);
    $('#dpStart').onclick = () => starters(again);
    const rows = d.rows || [], names = Object.fromEntries((d.courses || []).map(c => [c.id, c.title]));
    if (!rows.length) {
      body().replaceChildren(emptyState('Nothing here yet. Start with the usual list: it works out dates for no-show reports, roster checks, final grades and the rest from your term, and you keep the ones that apply.',
        'See the usual list', () => starters(again)));
      return;
    }
    const soon = addDays(d.today, 14);
    const left = rows.filter(r => !r.done);
    const groups = [['Overdue', left.filter(r => r.due && r.due < d.today)], ['Next two weeks', left.filter(r => r.due >= d.today && r.due <= soon)],
      ['Later', left.filter(r => r.due > soon)], ['No date', left.filter(r => !r.due)]];
    const pick = String((parts || [])[0] || '');
    body().innerHTML = groups.filter(g => g[1].length).map(([name, list]) => `<section class="dkGroup ${name === 'Overdue' ? 'now' : ''}"><h2>${name}</h2>
      <ul class="dkList">${list.map(r => dutyHtml(r, names, r.id === pick)).join('')}</ul></section>`).join('')
      + (left.length ? '' : '<p class="dkLead">All done.</p>')
      + (rows.length > left.length ? `<details class="dkOff"><summary>${plural(rows.length - left.length, 'thing')} done</summary><ul class="dkList">${
        rows.filter(r => r.done).sort((a, b) => (a.done < b.done ? 1 : -1)).map(r => `<li class="dkRow"><span class="dkTick on" aria-hidden="true"></span>
          <div class="dkText"><b>${esc(r.title)}</b><p>Done ${esc(day(r.done))}</p></div>
          <div class="dkActs"><button class="btn sm" type="button" data-undo="${esc(r.id)}">Not done</button></div></li>`).join('')}</ul></details>` : '');
    wireRows(body(), () => { again(); if (window.shell) window.shell.refresh(); });
    body().querySelectorAll('[data-undo]').forEach(b => { b.onclick = () => post(`/desk/duties/${b.dataset.undo}/done`, { undo: true }).then(() => again(), said); });
    body().querySelectorAll('[data-edit]').forEach(b => { b.onclick = () => editDuty(rows.find(r => r.id === b.dataset.edit), d, again); });
    body().querySelectorAll('[data-step]').forEach(b => { b.onchange = () => {
      const r = rows.find(x => x.id === b.dataset.of);
      r.steps[+b.dataset.step].done = b.checked;
      post('/desk/duties', { id: r.id, steps: r.steps }).catch(err => { b.checked = !b.checked; said(err); });
    }; });
    const at = pick && body().querySelector('.dkRow.picked');
    if (at) at.scrollIntoView({ block: 'center' });
  }
  function dutyHtml(r, names, picked) {
    const meta = [names[r.course_id], r.due ? day(r.due) + (r.time ? ', ' + r.time : '') : '', r.due && !/^[A-Z][a-z]{2} /.test(r.say) ? r.say : '',
      r.repeat ? 'repeats ' + r.repeat : ''].filter(Boolean);
    return `<li class="dkRow${picked ? ' picked' : ''}"><button class="dkTick" type="button" data-done="${esc(r.id)}" aria-label="Mark done: ${esc(r.title)}" title="Mark done"></button>
      <div class="dkText"><b>${esc(r.title)}</b><p>${esc(meta.join(' · '))}</p>${r.note ? `<p class="dkNote">${esc(r.note)}</p>` : ''}
        ${(r.steps || []).length ? `<ul class="dkSteps">${r.steps.map((s, i) => `<li><label><input type="checkbox" data-of="${esc(r.id)}" data-step="${i}"${s.done ? ' checked' : ''}> ${esc(s.text)}</label></li>`).join('')}</ul>` : ''}</div>
      <div class="dkActs">${r.link ? `<a class="btn sm" href="${esc(r.link)}" target="_blank" rel="noopener">Open the form</a>` : ''}
        <button class="btn sm" type="button" data-edit="${esc(r.id)}" aria-label="Change: ${esc(r.title)}">Change</button></div></li>`;
  }
  function editDuty(r, d, again) {
    const x = r || {};
    const m = openModal(`<h3>${r ? 'Change this' : 'Add something to do'}</h3><form id="dpForm" class="dkForm">
      ${field('dpTitle', 'What has to be done', `<input id="dpTitle" type="text" maxlength="200" required autofocus value="${esc(x.title || '')}">`)}
      <div class="dkPair">${field('dpDue', 'Due', `<input id="dpDue" type="date" value="${esc(x.due || '')}">`)}
        ${field('dpTime', 'Time, if it matters', `<input id="dpTime" type="text" maxlength="20" placeholder="noon" value="${esc(x.time || '')}">`)}
        ${field('dpRepeat', 'Repeats', `<select id="dpRepeat">${options([['', 'No'], ['weekly', 'Every week'], ['monthly', 'Every month']], x.repeat || '')}</select>`)}</div>
      ${field('dpCourse', 'Class', `<select id="dpCourse">${options((d.courses || []).map(c => [c.id, c.title]), x.course_id || '', 'Not about one class')}</select>`)}
      ${field('dpLink', 'Link to the form or page', `<input id="dpLink" type="url" placeholder="https://" value="${esc(x.link || '')}">`)}
      ${field('dpNote', 'Notes', `<textarea id="dpNote" rows="3">${esc(x.note || '')}</textarea>`)}
      ${field('dpSteps', 'Steps, one on each line', `<textarea id="dpSteps" rows="3">${esc((x.steps || []).map(s => s.text).join('\n'))}</textarea>`)}
      <p class="dkBad" id="dpBad" role="alert"></p>
      <div class="foot">${r ? '<button class="btn danger" type="button" id="dpDrop">Delete</button>' : ''}<span class="spacer"></span>
        <button class="btn" type="button" id="dpCancel">Cancel</button><button class="btn primary">Save</button></div></form>`, { cls: 'narrow' });
    m.querySelector('#dpCancel').onclick = closeModal;
    if (r) m.querySelector('#dpDrop').onclick = () => post(`/desk/duties/${r.id}/remove`).then(() => { closeModal(); again(); }, err => { m.querySelector('#dpBad').textContent = err.message; });
    m.querySelector('#dpForm').onsubmit = async ev => {
      ev.preventDefault();
      const v = id => m.querySelector('#' + id).value;
      const was = Object.fromEntries((x.steps || []).map(s => [s.text, s.done]));
      try {
        const got = await post('/desk/duties', { ...(r ? { id: r.id } : {}), title: v('dpTitle'), due: v('dpDue'), time: v('dpTime'), repeat: v('dpRepeat'),
          course_id: v('dpCourse'), link: v('dpLink'), note: v('dpNote'),
          steps: v('dpSteps').split('\n').map(t => t.trim()).filter(Boolean).map(t => ({ text: t, done: !!was[t] })) });
        closeModal(); again(got.row && got.row.id); if (window.shell) window.shell.refresh();
      } catch (err) { m.querySelector('#dpBad').textContent = err.message; }
    };
  }
  /* A list to tick, whichever way the rows were found. */
  function tickList(title, hint, rows, again, all) {
    const m = openModal(`<h3>${esc(title)}</h3><p class="hint">${esc(hint)}</p>
      <label class="dkAll"><input type="checkbox" id="dtAll"${all ? ' checked' : ''}> All of them</label>
      <ul class="dkTicks">${rows.map((r, i) => `<li><input type="checkbox" id="dt${i}" data-i="${i}"${all ? ' checked' : ''}>
        <label for="dt${i}">${esc(r.title)}${r.note ? `<small>${esc(r.note)}</small>` : ''}</label>
        <input type="date" aria-label="Due date for ${esc(r.title)}" data-due="${i}" value="${esc(r.due || '')}"></li>`).join('')}</ul>
      <p class="dkBad" id="dtBad" role="alert"></p>
      <div class="foot"><span class="spacer"></span><button class="btn" type="button" id="dtCancel">Cancel</button>
        <button class="btn primary" type="button" id="dtGo">Add the ticked ones</button></div>`, { cls: 'wide' });
    const boxes = [...m.querySelectorAll('[data-i]')];
    m.querySelector('#dtAll').onchange = ev => boxes.forEach(b => { b.checked = ev.target.checked; });
    m.querySelector('#dtCancel').onclick = closeModal;
    m.querySelector('#dtGo').onclick = async () => {
      const want = boxes.filter(b => b.checked).map(b => ({ ...rows[+b.dataset.i], due: m.querySelector(`[data-due="${b.dataset.i}"]`).value }));
      if (!want.length) { m.querySelector('#dtBad').textContent = 'Tick at least one.'; return; }
      try { const got = await post('/desk/duties', { rows: want }); closeModal(); setStatus(plural(got.added, 'item') + ' added', 'ok'); again(); if (window.shell) window.shell.refresh(); }
      catch (err) { m.querySelector('#dtBad').textContent = err.message; }
    };
  }
  async function starters(again) {
    let rows;
    try { rows = (await api('/desk/duties/starters')).rows || []; } catch (err) { said(err); return; }
    if (!rows.length) { setStatus('nothing to suggest: read Canvas first, or it is all on your list already', 'ok'); return; }
    const today = isoDay(new Date());
    const ahead = rows.filter(r => r.due >= today);
    tickList('The usual list for your classes', `Dates are worked out from each class’s start and end, so check them against the college calendar.${
      ahead.length < rows.length ? ` ${plural(rows.length - ahead.length, 'one')} already past ${rows.length - ahead.length === 1 ? 'is' : 'are'} left out.` : ''}`, ahead, again, true);
  }
  function fromMail(d, again) {
    const m = openModal(`<h3>Find the tasks in an email</h3>${field('dmText', 'Paste the email', '<textarea id="dmText" rows="11" autofocus></textarea>',
      'Student names you teach are swapped for tags before Claude reads it. “Find the dates” stays on this computer and uses no AI.')}
      <p class="dkBad" id="dmBad" role="alert"></p><div class="foot"><span class="spacer"></span>
      <button class="btn" type="button" id="dmCancel">Cancel</button><button class="btn" type="button" id="dmDates">Find the dates</button>
      <button class="btn ai" type="button" id="dmClaude">Read with Claude</button></div>`, { cls: 'narrow' });
    const text = () => m.querySelector('#dmText').value;
    const got = r => {
      if (!(r.rows || []).length) { openModal(`<h3>Nothing found</h3><p>That email didn’t ask for anything with a date. You can still add it yourself.</p><div class="foot"><span class="spacer"></span><button class="btn primary" type="button" id="dmClose">Close</button></div>`, { cls: 'narrow' }).querySelector('#dmClose').onclick = closeModal; return; }
      tickList('What that email asks for', 'Tick what’s yours to do and fix any date that’s wrong.', r.rows, again, r.by === 'claude');
    };
    m.querySelector('#dmCancel').onclick = closeModal;
    m.querySelector('#dmDates').onclick = async () => {
      try { got(await post('/desk/duties/read', { text: text() })); } catch (err) { m.querySelector('#dmBad').textContent = err.message; }
    };
    m.querySelector('#dmClaude').onclick = () => {
      const words = text();
      if (!words.trim()) { m.querySelector('#dmBad').textContent = 'Paste the email first.'; return; }
      runJob('Reading the email', () => post('/desk/duties/read', { text: words, claude: true }), got, { autoClose: true });
    };
  }

  /* ----------------------------------------------------------- reach out */
  async function openReach(parts) {
    const tab = (parts || [])[0] === 'log' ? 'log' : 'who';
    const still = open('Reach out', '');
    areaTabs([{ id: 'who', label: 'Who needs a word' }, { id: 'log', label: 'Who you’ve been in touch with' }], tab, id => { location.hash = '#/reach' + (id === 'log' ? '/log' : ''); });
    let d;
    try { d = await api('/desk/reach'); } catch (err) { if (still()) broke(err, () => openReach(parts)); return; }
    if (!still()) return;
    const again = () => { openReach(parts); if (window.shell) window.shell.refresh(); };
    acts('<button class="btn" id="drNote" type="button">Write down a contact…</button>');
    $('#drNote').onclick = () => noteContact(d, {}, again);
    if (tab === 'log') return drawLog(d, again);
    const rows = d.rows || [];
    const nobody = 'Nobody stands out. Everyone has turned something in lately and opened the class.';
    if (!rows.length && !d.at) return firstRead(still, again, nobody);
    if (!rows.length) { body().replaceChildren(emptyState(nobody)); return; }
    body().innerHTML = `<p class="dkLead">${plural(rows.length, 'student')} missing work, or quiet for ${d.quiet_days} days or more. The message under each is a draft; change anything before you send.</p>
      <ul class="dkPeople">${rows.map((r, i) => `<li class="dkPerson" data-i="${i}">
        <input type="checkbox" class="drPick" aria-label="Pick ${esc(r.name)} in ${esc(r.course)}">
        <div><h2><a href="#/student/${esc(r.user_id)}">${esc(r.name)}</a> <span class="dkCourse">${esc(r.course)}</span></h2>
          <p>${esc(cap(r.reasons.join('; ')))}. ${r.current == null || /%/.test(r.reasons.join()) ? '' : `At ${num(r.current)}% (${esc(r.letter)}). `}${
            r.last_activity ? 'Last opened the class ' + esc(day(r.last_activity)) + '.' : ''}</p>
          ${r.contact ? `<p class="dkNote">You were in touch ${esc(day(r.contact.at))} by ${esc(r.contact.how)}: ${esc(r.contact.about)}</p>` : ''}
          <details><summary>Message${r.still_open ? ` · ${plural(r.still_open, 'thing')} they can still turn in` : ''}</summary>
            <label class="srOnly" for="drS${i}">Subject</label><input id="drS${i}" type="text" class="drSubject" value="${esc(r.subject)}">
            <label class="srOnly" for="drB${i}">Message to ${esc(r.name)}</label><textarea id="drB${i}" class="drBody" rows="9">${esc(r.draft)}</textarea></details></div>
        <div class="dkActs"><button class="btn sm" type="button" data-send="${i}">Send this one…</button>
          <button class="btn sm" type="button" data-note="${i}">I called or emailed…</button></div></li>`).join('')}</ul>
      <div class="dkBar" id="drBar" hidden><span id="drN"></span><button class="btn primary" type="button" id="drSend">Send these messages…</button></div>`;
    const items = [...body().querySelectorAll('.dkPerson')];
    const msg = li => { const r = rows[+li.dataset.i]; return { user_id: r.user_id, course_id: r.course_id, subject: li.querySelector('.drSubject').value, body: li.querySelector('.drBody').value }; };
    const send = list => runJobConfirmed('Sending messages', token => api('/desk/reach/send', { body: { messages: list, confirm: token || undefined } }),
      got => { setStatus(got.message, got.failed && got.failed.length ? 'err' : 'ok'); again(); },
      { verb: list.length === 1 ? 'Send it' : 'Send them', title: list.length === 1 ? 'Send this message?' : `Send ${list.length} messages?`, note: 'Each student gets their own private message in Canvas. It’s written down in your contact log.', autoClose: true });
    const count = () => { const n = body().querySelectorAll('.drPick:checked').length; $('#drBar').hidden = !n; $('#drN').textContent = plural(n, 'student') + ' picked'; };
    items.forEach(li => { li.querySelector('.drPick').onchange = count; });
    body().querySelectorAll('[data-send]').forEach(b => { b.onclick = () => send([msg(b.closest('.dkPerson'))]); });
    body().querySelectorAll('[data-note]').forEach(b => { b.onclick = () => noteContact(d, rows[+b.dataset.note], again); });
    $('#drSend').onclick = () => send(items.filter(li => li.querySelector('.drPick').checked).map(msg));
  }
  const cap = s => String(s || '').charAt(0).toUpperCase() + String(s || '').slice(1);
  function drawLog(d, again) {
    const rows = d.contacts || [];
    if (!rows.length) { body().replaceChildren(emptyState('Nothing written down yet. Messages you send from here are added by themselves; calls, emails and office visits you add.')); return; }
    body().innerHTML = `<div class="dkScroll"><table class="dkTable"><thead><tr><th>When</th><th>Student</th><th>How</th><th>About</th><th>What came of it</th><th>Check back</th><th><span class="srOnly">Actions</span></th></tr></thead><tbody>${
      rows.map((c, i) => `<tr><td>${esc(day(c.at))}</td><td><a href="#/student/${esc(c.user_id)}">${esc(c.name)}</a><small>${esc(c.course)}</small></td><td>${esc(c.how)}</td>
        <td>${esc(c.about)}</td><td>${esc(c.outcome || '')}</td><td>${esc(day(c.follow_up))}</td>
        <td><button class="btn sm" type="button" data-c="${i}" aria-label="Change the note about ${esc(c.name)}">Change</button></td></tr>`).join('')}</tbody></table></div>`;
    body().querySelectorAll('[data-c]').forEach(b => { b.onclick = () => noteContact(d, rows[+b.dataset.c], again, true); });
  }
  function noteContact(d, r, again, old) {
    const people = d.people || [];
    const at = people.findIndex(p => p.user_id === r.user_id && p.course_id === r.course_id);
    const m = openModal(`<h3>${old ? 'Change this note' : 'Write down a contact'}</h3><form id="dcForm" class="dkForm">
      ${old ? `<p><b>${esc(r.name)}</b>, ${esc(r.how)}, ${esc(day(r.at))}</p>` : `
      ${field('dcWho', 'Student', `<select id="dcWho" required autofocus>${options(people.map((p, i) => [i, `${p.name} · ${p.course}`]), at < 0 ? '' : at, 'Pick a student')}</select>`)}
      <div class="dkPair">${field('dcHow', 'How', `<select id="dcHow">${options((d.ways || []).map(w => [w, cap(w)]), 'email')}</select>`)}
        ${field('dcOn', 'When', `<input id="dcOn" type="date" value="${isoDay(new Date())}">`)}</div>`}
      ${field('dcAbout', 'What it was about', `<textarea id="dcAbout" rows="3" required>${esc(old ? r.about : '')}</textarea>`)}
      ${field('dcOut', 'What came of it', `<textarea id="dcOut" rows="2">${esc(old ? r.outcome || '' : '')}</textarea>`)}
      ${field('dcBack', 'Check back on', `<input id="dcBack" type="date" value="${esc(old ? r.follow_up || '' : '')}">`, 'It shows on Today when the day comes.')}
      <p class="dkBad" id="dcBad" role="alert"></p><div class="foot">${old ? '<button class="btn danger" type="button" id="dcDrop">Delete</button>' : ''}<span class="spacer"></span>
      <button class="btn" type="button" id="dcCancel">Cancel</button><button class="btn primary">Save</button></div></form>`, { cls: 'narrow' });
    const v = id => m.querySelector('#' + id).value;
    const save = async data => { try { await post('/desk/contacts', data); closeModal(); again(); } catch (err) { m.querySelector('#dcBad').textContent = err.message; } };
    m.querySelector('#dcCancel').onclick = closeModal;
    if (old) m.querySelector('#dcDrop').onclick = () => save({ id: r.id, remove: true });
    m.querySelector('#dcForm').onsubmit = ev => {
      ev.preventDefault();
      const words = { about: v('dcAbout'), outcome: v('dcOut'), follow_up: v('dcBack') };
      if (old) return save({ id: r.id, ...words });
      const p = people[+v('dcWho')];
      return save({ user_id: p.user_id, course_id: p.course_id, how: v('dcHow'), on: v('dcOn'), ...words });
    };
  }

  /* ---------------------------------------------------------- extensions */
  async function openExtend(parts) {
    const still = open('Extensions', '', '<a class="btn" href="#/extensions">A longer absence…</a>');
    let d;
    try { d = await api('/desk/exceptions'); } catch (err) { if (still()) broke(err, () => openExtend(parts)); return; }
    if (!still()) return;
    const again = () => openExtend(parts);
    const courses = d.courses || [], cfg = d.settings || {};
    if (!courses.length) return firstRead(still, again, 'You have no classes with students in them this term.');
    acts('<a class="btn" href="#/extensions">A longer absence…</a><button class="btn" id="deHand" type="button">Write down one given elsewhere…</button>');
    $('#deHand').onclick = () => byHand(d, again);
    const who = String((parts || [])[0] || '');
    const theirs = who && !(courses.find(c => c.id === mem.course) || { students: [] }).students.some(s => s.id === who)
      && courses.find(c => c.students.some(s => s.id === who));
    if (theirs) mem.course = theirs.id;
    const rule = `${plural(cfg.free_extensions, 'free extension')} for each student in each class, ${plural(cfg.extension_days, 'day')}${cfg.tests_excluded ? ', not on tests' : ''}`;
    body().innerHTML = `<div class="dkCols even"><section class="dkCard"><h2>Give one student more time</h2><div class="dkForm">
        ${field('deCourse', 'Class', `<select id="deCourse">${options(courses.map(c => [c.id, c.title]), mem.course)}</select>`)}
        ${field('deWho', 'Student', '<select id="deWho"></select>')}${field('deWhat', 'Assignment', '<select id="deWhat"></select>')}
        <div class="dkPair">${field('deTo', 'New due date', '<input id="deTo" type="date">')}
          ${field('deKind', 'Why', `<select id="deKind">${options((d.kinds || []).map(k => [k, cap(k)]), 'standing rule')}</select>`)}</div>
        ${field('deNote', 'Note to yourself', '<input id="deNote" type="text" maxlength="500">')}
        <div class="row"><button class="btn primary" type="button" id="deGo" disabled>Move the date…</button></div></div>
        <p class="hint">Your rule: ${esc(rule)}. <a href="#/settings">Change it</a></p></section>
      <section class="dkCard" id="deSays" aria-live="polite"><h2>Before you say yes</h2><p class="hint">Pick a student and an assignment to see what they’ve had already.</p></section></div>
      <section class="dkGroup"><h2>Given this term</h2>${historyHtml(d.rows || [])}</section>`;
    const el = id => $('#' + id);
    const course = () => courses.find(c => c.id === el('deCourse').value);
    const fill = () => {
      const c = course(), today = isoDay(new Date());
      mem.course = c.id;
      el('deWho').innerHTML = options(c.students.map(s => [s.id, s.sortable || s.name]), who, 'Pick a student');
      const near = [...c.assignments].sort((a, b) => Math.abs(asDate(a.due) - Date.now()) - Math.abs(asDate(b.due) - Date.now()));
      el('deWhat').innerHTML = options(c.assignments.map(a => [a.id, `${a.name} (due ${day(a.due)}${isoDay(new Date(a.due)) < today ? ', past' : ''})`]), (near[0] || {}).id, 'Pick an assignment');
      setDate();
    };
    const setDate = () => {
      const a = course().assignments.find(x => x.id === el('deWhat').value);
      if (a) {
        const due = isoDay(new Date(a.due)), today = isoDay(new Date());
        el('deTo').value = addDays(due < today ? today : due, +cfg.extension_days || 3);
      }
      ask();
    };
    let seq = 0;
    const ask = async () => {
      const mine = ++seq, want = { course_id: el('deCourse').value, user_id: el('deWho').value, assignment_id: el('deWhat').value, to: el('deTo').value };
      el('deGo').disabled = true;
      const box = el('deSays');
      if (!want.user_id || !want.assignment_id || !want.to) { box.innerHTML = '<h2>Before you say yes</h2><p class="hint">Pick a student and an assignment to see what they’ve had already.</p>'; return; }
      box.innerHTML = '<h2>Before you say yes</h2><p class="hint">Reading their dates in Canvas…</p>';
      let p;
      try { p = await post('/desk/exceptions/preview', want); }
      catch (err) { if (mine === seq && still()) box.innerHTML = `<h2>Before you say yes</h2><p class="dkBad">${esc(err.message)}</p>`; return; }
      if (mine !== seq || !still()) return;
      const v = p.verdict || {};
      box.innerHTML = `<h2>Before you say yes</h2><p class="dkVerdict ${v.ok ? 'ok' : 'no'}">${esc(v.ok ? 'Within your rule. ' : '')}${esc(v.why || '')}</p>
        <dl class="dkFacts"><dt>Due now</dt><dd>${esc(p.from_text)}</dd><dt>Would be</dt><dd>${esc(p.to_text)}</dd>${p.lock_text ? `<dt>Closes</dt><dd>${esc(p.lock_text)}</dd>` : ''}</dl>
        ${p.outside ? '<p class="dkWarn">This opens on a publisher’s site. Move the date there too; it’s added to your paperwork when you give this.</p>' : ''}
        ${(v.before || []).length ? `<h3>Already had in this class</h3><ul class="dkPlain">${v.before.map(b => `<li>${esc(b.assignment || 'An assignment')}: ${esc(b.kind || 'given')}, ${esc(day(b.at))}</li>`).join('')}</ul>` : ''}`;
      el('deGo').disabled = false;
      el('deGo').onclick = () => runJobConfirmed('Moving the due date', token => api('/desk/exceptions', { body: { ...want, kind: el('deKind').value, note: el('deNote').value, confirm: token || undefined } }),
        got => { given(got, want); again(); if (window.shell) window.shell.refresh(); },
        { verb: 'Move the date', title: 'Move this student’s due date?', note: 'Only this student’s date changes. Nothing has changed yet.', autoClose: true });
    };
    el('deCourse').onchange = fill; el('deWhat').onchange = setDate; el('deWho').onchange = ask; el('deTo').onchange = ask;
    fill();
    wireHistory(d.rows || [], again);
  }
  function given(got, want) {
    const m = openModal(`<h3>Done</h3><p>${esc(got.message)}</p>${got.outside ? '<p class="dkWarn">Move it on the publisher’s site too. It’s on your paperwork list so it isn’t forgotten.</p>' : ''}
      ${field('dgText', 'Tell them, if you like', `<textarea id="dgText" rows="6">${esc(got.reply)}</textarea>`)}
      <div class="foot"><span class="spacer"></span><button class="btn" type="button" id="dgClose">Close</button><button class="btn primary" type="button" id="dgSend">Send in Canvas…</button></div>`, { cls: 'narrow' });
    m.querySelector('#dgClose').onclick = closeModal;
    m.querySelector('#dgSend').onclick = () => {
      const text = m.querySelector('#dgText').value;
      runJobConfirmed('Sending the message', token => api('/desk/reach/send', { body: { messages: [{ user_id: want.user_id, course_id: want.course_id, subject: 'Your new due date', body: text }], confirm: token || undefined } }),
        r => setStatus(r.message, 'ok'), { verb: 'Send it', title: 'Send this message?', autoClose: true });
    };
  }
  function historyHtml(rows) {
    if (!rows.length) return '<p class="hint">None yet.</p>';
    return `<div class="dkTools"><label for="deFind">Find</label> <input id="deFind" type="search" placeholder="a name, a class, an assignment"></div>
      <div class="dkScroll"><table class="dkTable" id="deRows"><thead><tr><th>Student</th><th>Assignment</th><th>Was due</th><th>New date</th><th>Why</th><th>Given</th><th><span class="srOnly">Actions</span></th></tr></thead><tbody>${rows.map((r, i) => `<tr>
        <td><a href="#/student/${esc(r.user_id)}">${esc(r.name)}</a><small>${esc(r.course)}</small></td><td>${esc(r.assignment)}</td><td>${esc(day(r.was))}</td><td>${esc(day(r.now))}</td>
        <td>${esc(cap(r.kind) || (r.absence ? 'Absence' : ''))}${r.note ? `<small>${esc(r.note)}</small>` : ''}</td><td>${esc(day(r.at))}<small>${r.how === 'canvas' ? 'in Canvas' : 'written down'}</small></td>
        <td>${r.how === 'canvas' ? '' : `<button class="btn sm" type="button" data-drop="${i}" aria-label="Remove the note for ${esc(r.name)}">Remove</button>`}</td></tr>`).join('')}</tbody></table></div>`;
  }
  function wireHistory(rows, again) {
    const box = $('#deFind');
    if (box) box.oninput = () => { const w = box.value.toLowerCase(); $('#deRows').querySelectorAll('tbody tr').forEach(tr => { tr.hidden = !tr.textContent.toLowerCase().includes(w); }); };
    body().querySelectorAll('[data-drop]').forEach(b => { b.onclick = () => post(`/desk/exceptions/${encodeURIComponent(rows[+b.dataset.drop].id)}/remove`).then(again, said); });
  }
  function byHand(d, again) {
    const people = d.courses.flatMap(c => c.students.map(s => ({ c, s })));
    const m = openModal(`<h3>Write down an extension given elsewhere</h3><p class="hint">On paper, on a publisher’s site, or before you used this. Canvas isn’t changed.</p><form id="dhForm" class="dkForm">
      ${field('dhWho', 'Student', `<select id="dhWho" required autofocus>${options(people.map((p, i) => [i, `${p.s.sortable || p.s.name} · ${p.c.title}`]), '', 'Pick a student')}</select>`)}
      ${field('dhWhat', 'Assignment', '<input id="dhWhat" type="text" required maxlength="200">')}
      <div class="dkPair">${field('dhWas', 'Was due', '<input id="dhWas" type="date">')}${field('dhTo', 'New date', '<input id="dhTo" type="date" required>')}
      ${field('dhKind', 'Why', `<select id="dhKind">${options(d.kinds.map(k => [k, cap(k)]), 'standing rule')}</select>`)}</div>
      ${field('dhNote', 'Note', '<input id="dhNote" type="text" maxlength="500">')}<p class="dkBad" id="dhBad" role="alert"></p>
      <div class="foot"><span class="spacer"></span><button class="btn" type="button" id="dhCancel">Cancel</button><button class="btn primary">Save</button></div></form>`, { cls: 'narrow' });
    m.querySelector('#dhCancel').onclick = closeModal;
    m.querySelector('#dhForm').onsubmit = async ev => {
      ev.preventDefault();
      const v = id => m.querySelector('#' + id).value, p = people[+v('dhWho')];
      try {
        await post('/desk/exceptions', { by_hand: true, course_id: p.c.id, user_id: p.s.id, assignment: v('dhWhat'), was: v('dhWas'), to: v('dhTo'), kind: v('dhKind'), note: v('dhNote') });
        closeModal(); again();
      } catch (err) { m.querySelector('#dhBad').textContent = err.message; }
    };
  }

  /* ------------------------------------------------------------ announce */
  async function openAnnounce(parts) {
    const at = (parts || [])[0] || '';
    const tab = at === 'answers' ? 'answers' : 'new';
    const still = open('Announce', '');
    areaTabs([{ id: 'new', label: 'New announcement' }, { id: 'answers', label: 'Saved answers' }], tab, id => { location.hash = '#/announce' + (id === 'answers' ? '/answers' : ''); });
    let d, answers;
    try { [d, answers] = await Promise.all([api('/desk/today'), api('/desk/answers')]); } catch (err) { if (still()) broke(err, () => openAnnounce(parts)); return; }
    if (!still()) return;
    if (tab === 'answers') return drawAnswers(answers.rows || [], () => openAnnounce(parts));
    let courses = d.courses || [];
    if (!at && !courses.length) return firstRead(still, () => openAnnounce(parts), 'You have no classes with students in them this term.');
    if (at && !courses.some(c => String(c.id) === at)) courses = [...courses, { id: at, title: courseTitle(await ensureCourse(at)) }];
    if (!still()) return;
    const same = (d.items || []).filter(i => i.kind === 'same' && String(i.course_id) === at);
    const topic = same.length && same[0].title.includes(': ') ? same[0].title.split(': ').slice(1).join(': ') : '';
    body().innerHTML = `<div class="dkCols"><section class="dkCard"><div class="dkForm">
        ${field('daTitle', 'Title', `<input id="daTitle" type="text" maxlength="200" value="${esc(cap(topic))}">`)}
        ${field('daText', 'What to say', '<textarea id="daText" rows="11"></textarea>', 'Leave a blank line between paragraphs. Start a line with a dash for a list. Links work.')}
        <fieldset><legend>Classes</legend>${courses.map(c => `<label><input type="checkbox" class="daC" value="${esc(c.id)}"${String(c.id) === at || (!at && courses.length === 1) ? ' checked' : ''}> ${esc(c.title)}</label>`).join('')}</fieldset>
        ${field('daLater', 'Post it later (leave empty for now)', '<input id="daLater" type="datetime-local">')}
        <p class="dkBad" id="daBad" role="alert"></p><div class="row"><button class="btn primary" type="button" id="daGo">Post it…</button></div></div></section>
      <div class="dkSide">${same.map(i => `<section class="dkCard"><h2>What they’re asking</h2><p class="hint">${esc(i.course)}</p><ul class="dkQuotes">${i.threads.map(t => `<li><a href="#/inbox/${esc(t.id)}">${esc(t.name)}</a> ${esc(t.text)}</li>`).join('')}</ul></section>`).join('')}
        ${(answers.rows || []).length ? `<section class="dkCard"><h2>Saved answers</h2><ul class="dkSaved">${answers.rows.slice(0, 12).map((a, i) => `<li><button class="btn sm" type="button" data-use="${i}" aria-label="Add ${esc(a.title)}">Add</button><div><b>${esc(a.title)}</b><p>${esc(a.text)}</p></div></li>`).join('')}</ul></section>` : ''}</div></div>`;
    const title = $('#daTitle'), text = $('#daText');
    guardUnsaved(() => !!text.isConnected && !!text.value.trim());
    body().querySelectorAll('[data-use]').forEach(b => { b.onclick = () => {
      const a = answers.rows[+b.dataset.use];
      text.value = (text.value.trim() ? text.value.replace(/\s+$/, '') + '\n\n' : '') + a.text;
      if (!title.value.trim()) title.value = a.title;
      text.focus();
      post('/desk/answers', { id: a.id, used: true }).catch(() => {});
    }; });
    $('#daGo').onclick = () => {
      const ids = [...body().querySelectorAll('.daC:checked')].map(c => c.value), later = $('#daLater').value;
      const bad = !title.value.trim() ? 'Give it a title.' : !text.value.trim() ? 'Write something to say.' : !ids.length ? 'Pick at least one class.' : '';
      $('#daBad').textContent = bad;
      if (bad) return;
      const data = { title: title.value, text: text.value, course_ids: ids, ...(later ? { later: new Date(later).toISOString() } : {}) };
      runJobConfirmed('Posting the announcement', token => api('/desk/announce', { body: { ...data, confirm: token || undefined } }), async got => {
        if ((got.failed || []).length) { setStatus(got.message + ' ' + got.failed[0].error, 'err'); if (!(got.done || []).length) return; } else setStatus(got.message, 'ok');
        text.value = '';
        // It answered them, so the line on Today can go. Their messages stay in the inbox.
        await Promise.all(same.map(i => post('/desk/hide', { id: i.id, days: 14 }).catch(() => {})));
        location.hash = '#/';
      }, { verb: later ? 'Schedule it' : 'Post it', title: later ? 'Schedule this announcement?' : 'Post this announcement?', note: 'Nothing has been posted yet.', autoClose: true });
    };
  }
  function drawAnswers(rows, again) {
    body().innerHTML = `<p class="dkLead">Words you type over and over. Add them to an announcement here, or to a reply in the Inbox.</p>
      <div class="row"><button class="btn primary" type="button" id="dwNew">Add an answer</button></div>
      <ul class="dkList">${rows.map((a, i) => `<li class="dkRow"><span></span><div class="dkText"><b>${esc(a.title)}</b><p class="dkPre">${esc(a.text)}</p></div>
        <div class="dkActs"><button class="btn sm" type="button" data-a="${i}" aria-label="Change ${esc(a.title)}">Change</button></div></li>`).join('')}</ul>`;
    const edit = a => {
      const m = openModal(`<h3>${a ? 'Change this answer' : 'Add an answer'}</h3><form id="dwForm" class="dkForm">${field('dwTitle', 'Name', `<input id="dwTitle" type="text" maxlength="120" required autofocus value="${esc(a ? a.title : '')}">`)}
        ${field('dwText', 'Words', `<textarea id="dwText" rows="8" required>${esc(a ? a.text : '')}</textarea>`)}<p class="dkBad" id="dwBad" role="alert"></p>
        <div class="foot">${a ? '<button class="btn danger" type="button" id="dwDrop">Delete</button>' : ''}<span class="spacer"></span><button class="btn" type="button" id="dwCancel">Cancel</button><button class="btn primary">Save</button></div></form>`, { cls: 'narrow' });
      const save = data => post('/desk/answers', data).then(() => { closeModal(); again(); }, err => { m.querySelector('#dwBad').textContent = err.message; });
      m.querySelector('#dwCancel').onclick = closeModal;
      if (a) m.querySelector('#dwDrop').onclick = () => save({ id: a.id, remove: true });
      m.querySelector('#dwForm').onsubmit = ev => { ev.preventDefault(); save({ ...(a ? { id: a.id } : {}), title: m.querySelector('#dwTitle').value, text: m.querySelector('#dwText').value }); };
    };
    $('#dwNew').onclick = () => edit(null);
    body().querySelectorAll('[data-a]').forEach(b => { b.onclick = () => edit(rows[+b.dataset.a]); });
  }
  /* The same answers beside the reply box in the Inbox. */
  async function answersFor(host, box, changed) {
    let rows;
    try { rows = (await api('/desk/answers')).rows || []; } catch (_) { return; }
    if (!rows.length || !host.isConnected) return;
    host.innerHTML = `<label>Saved answer <select>${options(rows.map((a, i) => [i, a.title]), '', 'Add one…')}</select></label>`;
    host.querySelector('select').onchange = ev => {
      const a = rows[+ev.target.value];
      if (ev.target.value === '' || !a) return;
      box.value = (box.value.trim() ? box.value.replace(/\s+$/, '') + '\n\n' : '') + a.text;
      ev.target.value = '';
      changed();
      box.focus();
      post('/desk/answers', { id: a.id, used: true }).catch(() => {});
    };
  }

  /* ------------------------------------------------------------ settings */
  async function openSettings() {
    const still = open('Settings', 'Your goals and rules. They change what this program points out, and nothing in Canvas.');
    let c;
    try { c = await api('/desk/settings'); } catch (err) { if (still()) broke(err, openSettings); return; }
    if (!still()) return;
    const numb = (id, label, unit, hint) => field('ds_' + id, label, `<span class="dkUnit"><input id="ds_${id}" data-k="${id}" type="number" min="0" value="${esc(c[id])}"> ${unit}</span>`, hint);
    body().innerHTML = `<form id="dsForm" class="dkForm dkSettings">
      <section class="dkCard"><h2>Goals</h2>${numb('reply_hours', 'Answer students within', 'hours')}${numb('grade_days', 'Grade within', 'days of the due date')}
        ${numb('quiet_days', 'Point out students who haven’t opened the class in', 'days')}</section>
      <section class="dkCard"><h2>Extension rule</h2>${numb('free_extensions', 'Free extensions', 'for each student in each class')}${numb('extension_days', 'Each one is', 'days')}
        <label class="dkCheck"><input type="checkbox" id="ds_tests"${c.tests_excluded ? ' checked' : ''}> Doesn’t cover tests, quizzes and exams</label></section>
      <section class="dkCard"><h2>Reports</h2>${numb('no_show_day', 'No-shows are due', 'days after class starts')}${numb('benchmark', 'An outcome is met at', 'percent')}</section>
      <section class="dkCard"><h2>Messages</h2>${field('ds_sign', 'How you sign off', `<input id="ds_sign" type="text" maxlength="120" value="${esc(c.signature || '')}">`, 'Goes at the end of check-in drafts.')}</section>
      <p class="dkBad" id="dsBad" role="alert"></p><div class="row"><button class="btn primary">Save</button></div></form>
      <section class="dkCard dkSettings" id="dsCopies"><h2>Copies and connection</h2><p>One spreadsheet for each class, in one file, from the last read of Canvas. It holds student names and grades, so keep it where you’d keep a paper gradebook.</p>
        <div class="row">${file('gradebooks.zip', 'Save every gradebook')}<button class="btn" type="button" id="dsToken">Canvas token…</button></div></section>`;
    $('#dsToken').onclick = () => openSetup();
    $('#dsForm').onsubmit = async ev => {
      ev.preventDefault();
      const data = { tests_excluded: $('#ds_tests').checked, signature: $('#ds_sign').value };
      body().querySelectorAll('[data-k]').forEach(i => { data[i.dataset.k] = i.value; });
      try { await post('/desk/settings', data); $('#dsBad').textContent = ''; setStatus('saved', 'ok'); if (window.shell) window.shell.refresh(); } catch (err) { $('#dsBad').textContent = err.message; }
    };
  }

  registerPage({ id: 'today', label: 'Today', open: openToday });
  registerPage({ id: 'paperwork', label: 'Paperwork', open: openPaperwork });
  registerPage({ id: 'reach', label: 'Reach out', open: openReach });
  registerPage({ id: 'extend', label: 'Extensions', open: openExtend });
  registerPage({ id: 'announce', label: 'Announce', open: openAnnounce });
  registerPage({ id: 'settings', label: 'Settings', open: openSettings });

  window.desk = { open, broke, sweep, rowHtml, wireRows, plural, day, ago, options, field, file, post, said, cap, isoDay, answersFor, noteContact };
})();
