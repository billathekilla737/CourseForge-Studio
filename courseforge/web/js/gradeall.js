/* CourseForge Studio - Grade all.

   One run across every assignment in a course that has work waiting (never
   graded, or handed in again after a grade), then one queue to review it all
   and one push for what was approved. The server is courseforge/gradeall.

   Three surfaces:
   - the plan, a dialog opened from the course's Grade page: what would run,
     every row ticked unless it cannot be graded here, untick to leave out;
   - the queue, #/c/<cid>/grade/all: every drafted grade, grouped by
     assignment, with the comment and the rubric open to edit and an Approve
     on each. Nothing in it reaches Canvas until it is approved;
   - the push, a dialog over the queue: the approved grades, planned
     read-only, then one confirmation for all of them. */
(function () {
  'use strict';

  S.ga = S.ga || { cid: null, data: null, filter: null, query: '', sort: null };

  const FILTER_KEY = 'cf.gradeAllFilter';
  const SORT_KEY = 'cf.gradeAllSort';
  /* Within each assignment: scores out of different totals do not belong in
     one ranking, so the sections stay and each is ordered the same way. */
  const SORTS = [
    { id: 'last', label: 'Last name A–Z' },
    { id: 'last-desc', label: 'Last name Z–A' },
    { id: 'first', label: 'First name A–Z' },
    { id: 'grade-desc', label: 'Grade, highest first' },
    { id: 'grade-asc', label: 'Grade, lowest first' },
    { id: 'flagged', label: 'Flagged first' },
    { id: 'late', label: 'Late first' },
  ];
  const FILTERS = [
    { id: 'review', label: 'To review', states: ['review'] },
    { id: 'approved', label: 'Approved', states: ['approved'] },
    { id: 'needs', label: 'Needs you', states: ['no_score', 'failed'] },
    { id: 'canvas', label: 'On Canvas', states: ['on_canvas'] },
    { id: 'all', label: 'All', states: null },
  ];

  const base = cid => `/courses/${encodeURIComponent(cid)}/grade-all`;
  const plural = (n, one, many) => `${n} ${n === 1 ? one : (many || one + 's')}`;
  const stillHere = cid => S.ga.cid === String(cid) && S.route
    && String(S.route.courseId) === String(cid) && S.route.parts[2] === 'grade'
    && S.route.parts[3] === 'all';

  async function pollJob(job, onTick) {
    for (;;) {
      const info = await api('/jobs/' + job);
      if (!info || info.state !== 'running') return info;
      if (onTick) onTick(info);
      await new Promise(r => setTimeout(r, 600));
    }
  }

  /* ============================================================ the plan */
  /* Two steps in one dialog. First what to grade. Then, before anything
     starts, the ask: what Claude should know for this run, and each ticked
     assignment's own notes. Grading starts only from the second step, so
     "Grade" never runs past the question. */
  function openGradeAllPlan(courseId) {
    const cid = String(courseId);
    const dialog = openModal(`
      <h3>Grade all</h3>
      <div class="sub">Checking Canvas for work waiting (reads only)…</div>
      <div class="foot"><button class="btn" id="gaPlanCancel" type="button">Cancel</button></div>`,
      { cls: 'gaPlanModal', label: 'Grade all' });
    $('#gaPlanCancel').onclick = () => closeModal();

    (async () => {
      let plan;
      try {
        const { job } = await api(base(cid) + '/plan', { body: {} });
        const info = await pollJob(job);
        if (!dialog.isConnected) return;
        if (!info || info.state !== 'done') throw new Error((info && info.error) || 'the check did not finish');
        plan = info.result || {};
      } catch (err) {
        if (!dialog.isConnected) return;
        dialog.innerHTML = `<h3>Grade all</h3>
          <div class="callout bad">${esc(firstLine(err.message))}</div>
          <div class="foot"><button class="btn" id="gaPlanCancel" type="button">Close</button></div>`;
        $('#gaPlanCancel').onclick = () => closeModal();
        return;
      }
      if (!dialog.isConnected) return;
      const rows = plan.assignments || [];
      // Regrade graded starts off every time the plan opens: left on, the
      // next Grade all would quietly replace finished grades.
      const state = { picked: new Set(rows.map(a => String(a.id))), text: plan.instructions || '',
                      regrade: false, notes: {} };
      paintPick(dialog, cid, plan, state);
    })();
  }

  const kindPills = a => [a.is_quiz ? 'quiz' : '', a.is_discussion ? 'discussion' : '',
    a.has_rubric ? '' : 'no rubric'].filter(Boolean)
    .map(k => `<span class="pill${k === 'no rubric' ? ' warn' : ''}">${esc(k)}</span>`).join(' ');

  /* The rows on offer: the assignments with work waiting, and with Regrade
     graded ticked, the ones already graded as well. */
  const poolOf = (plan, state) => (plan.assignments || [])
    .concat(state.regrade ? (plan.done || []) : []);

  /* `n` is how many submissions the run will grade. Regrade graded grades
     everyone who turned work in; an assignment whose count Canvas has not
     been asked for makes the total unknown (null) rather than a guess. */
  function chosenOf(plan, state) {
    const chosen = poolOf(plan, state).filter(a => state.picked.has(String(a.id)));
    let n = 0;
    for (const a of chosen) {
      if (!state.regrade) n += (a.fresh || 0) + (a.resubmitted || 0);
      else if (a.turned_in == null || n == null) n = null;
      else n += a.turned_in;
    }
    return { chosen, n, ids: chosen.map(a => String(a.id)) };
  }

  /* "12 submissions in 3 assignments", or "every submission in 3
     assignments" when the count is not known. */
  const howMany = (n, m) => n == null
    ? `every submission in ${plural(m, 'assignment')}`
    : `${plural(n, 'submission')} in ${plural(m, 'assignment')}`;

  /* Step 1: what to grade. */
  function paintPick(dialog, cid, plan, state) {
    const waitingRows = plan.assignments || [], skipped = plan.skipped || [];
    const done = plan.done || [];
    const rows = poolOf(plan, state);
    const doneIds = new Set(done.map(a => String(a.id)));
    const pickRow = a => `<tr${doneIds.has(String(a.id)) ? ' class="gaDone"' : ''}>
        <td><input type="checkbox" class="gaPick" value="${esc(a.id)}"
          ${state.picked.has(String(a.id)) ? 'checked' : ''} aria-label="Grade ${esc(a.name)}"></td>
        <td><b>${esc(a.name)}</b> ${kindPills(a)}</td>
        <td class="muted">${esc(fmtDate(a.due_at) || '—')}</td>
        <td class="num">${a.fresh || ''}</td>
        <td class="num">${a.resubmitted || ''}</td>
        ${state.regrade ? `<td class="num">${a.turned_in == null ? '?' : a.turned_in}</td>` : ''}
      </tr>`;
    const regradeBox = (waitingRows.length || done.length) ? `
      <label class="gaRegrade${state.regrade ? ' on' : ''}">
        <input type="checkbox" id="gaRegrade" ${state.regrade ? 'checked' : ''}>
        <span><b>Regrade graded</b> <span class="hint">Grade everyone who turned work in again,
          grades already on Canvas included, and list the assignments that are already
          graded (unticked) so you can add them.</span></span></label>` : '';
    const queued = plan.queue && plan.queue.counts;
    const queueLink = queued && queued.total
      ? `<a class="btn" id="gaPlanQueue" href="#/c/${esc(cid)}/grade/all">Open the review queue (${
        queued.review || 0} to review)</a>` : '';
    dialog.innerHTML = `
      <h3>Grade all <span class="gaStep">Step 1 of 2 · what to grade</span></h3>
      <div class="sub">Every assignment with work waiting: new hand-ins, and work
        handed in again after it was graded. Untick anything to leave out.
        Students who turned nothing in are left alone, and nothing reaches
        Canvas until you approve it in the review queue and push.</div>
      ${regradeBox}
      <div id="gaPlanBody" class="gaPlanBody">${rows.length ? `<table class="gaPlanTable"><thead><tr>
        <th><input type="checkbox" id="gaAll" aria-label="Tick every assignment"></th>
        <th>Assignment</th><th>Due</th><th class="num">New</th><th class="num">Resubmitted</th>
        ${state.regrade ? '<th class="num">Turned in</th>' : ''}
      </tr></thead><tbody>${waitingRows.map(pickRow).join('')}${state.regrade && done.length
        ? `<tr class="gaGroup"><td colspan="6">Already graded</td></tr>${done.map(pickRow).join('')}` : ''
      }</tbody></table>`
      : '<div class="callout ok">Nothing is waiting to be graded in this course.</div>'}
      ${skippedList(skipped)}</div>
      <p id="gaPlanNote" class="hint gaPlanNote"></p>
      <div class="foot">
        <button class="btn" id="gaPlanCancel" type="button">Cancel</button>
        ${queueLink}
        ${rows.length ? `<button class="btn primary" id="gaPlanGo" type="button">${state.regrade ? 'Regrade' : 'Grade'}</button>` : ''}
      </div>`;
    $('#gaPlanCancel').onclick = () => closeModal();
    const ql = $('#gaPlanQueue');
    if (ql) ql.onclick = () => closeModal();
    const rb = $('#gaRegrade');
    if (rb) {
      rb.onchange = () => {
        state.regrade = rb.checked;
        // Graded assignments are offered, never picked for you, and they
        // leave the run when the box is unticked again.
        if (!state.regrade) doneIds.forEach(id => state.picked.delete(id));
        paintPick(dialog, cid, plan, state);
        const again = $('#gaRegrade');
        if (again) again.focus();
      };
    }
    if (!rows.length) return;

    const picks = () => [...dialog.querySelectorAll('.gaPick')];
    const recount = () => {
      state.picked = new Set(picks().filter(p => p.checked).map(p => p.value));
      const { chosen, n } = chosenOf(plan, state);
      const go = $('#gaPlanGo');
      go.disabled = !chosen.length;
      // The ellipsis is the promise: the next screen asks before it starts.
      go.textContent = !chosen.length ? (state.regrade ? 'Regrade' : 'Grade')
        : `${state.regrade ? 'Regrade' : 'Grade'} ${howMany(n, chosen.length)}…`;
      $('#gaAll').checked = chosen.length === rows.length;
      $('#gaAll').indeterminate = chosen.length > 0 && chosen.length < rows.length;
      $('#gaPlanNote').textContent = !chosen.length ? ''
        : state.regrade
          ? 'Everyone who turned work in is graded again, grades already on Canvas included. Missing work is still left alone, and nothing reaches Canvas until you approve and push. Next you can tell Claude anything it should know.'
          : 'Counts are from Canvas. A student already drafted here is reviewed, not graded again. Next you can tell Claude anything it should know.';
    };
    picks().forEach(p => { p.onchange = recount; });
    $('#gaAll').onchange = ev => { picks().forEach(p => { p.checked = ev.target.checked; }); recount(); };
    recount();
    $('#gaPlanGo').onclick = () => {
      if (!state.picked.size) return;
      paintAsk(dialog, cid, plan, state);
    };
    const first = dialog.querySelector('.gaPick');
    if (first && !document.activeElement.closest('#gaRegrade, .gaRegrade')) first.focus();
  }

  /* Step 2: the ask. Nothing has started; Start grading is the only way in. */
  function paintAsk(dialog, cid, plan, state) {
    const { chosen, n, ids } = chosenOf(plan, state);
    dialog.innerHTML = `
      <h3>Grade all <span class="gaStep">Step 2 of 2 · anything Claude should know?</span></h3>
      <div class="sub">Nothing has started yet. ${esc(howMany(n, chosen.length))} will be
        ${state.regrade ? 'graded again, grades already on Canvas included,' : 'graded'} when you press
        <b>Start grading</b>. Leave the box empty to grade by each assignment's own rubric and notes.</div>
      <section class="gaInstr">
        <label class="gaInstrLbl" for="gaInstr">Instructions for this run</label>
        <p class="hint">Read for every assignment below, on top of its own notes. They
          override the rubric where the two disagree, the same as the instructions box on an
          assignment page, and they stay on each assignment for later re-grades until the next
          run replaces them. Claude reads what you write here for anything about late work and
          says below what it understood; that reading decides the late penalty for the run.
          Names are swapped for tags before anything is sent.</p>
        <textarea id="gaInstr" rows="5" maxlength="8000"
          placeholder="For example: Do not take off any points for submissions being late. Don't take points off for file names. If the render is missing but the .blend is there, grade the .blend and say so in the comment.">${
          esc(state.text || '')}</textarea>
        <p id="gaLate" class="gaLate" aria-live="polite"></p>
      </section>
      <div class="gaNotesHead">Each assignment's own notes</div>
      <table class="gaPlanTable gaNotesTable"><tbody>${chosen.map(a => `<tr>
        <td><b>${esc(a.name)}</b></td>
        <td class="gaNotesPreview muted" data-notes-preview="${esc(a.id)}">${
          esc(String(a.notes || '').trim() ? clip(a.notes, 90) : 'none')}</td>
        <td class="gaNotesBtn">${notesButton(a)}</td>
      </tr>
      <tr class="gaNotesRow" data-notes-for="${esc(a.id)}" hidden><td colspan="3">
        <label class="gaLbl" for="gaNotes-${esc(a.id)}">Instructions for ${esc(a.name)} only.
          Saved to the assignment, the same box as on its page.</label>
        <textarea id="gaNotes-${esc(a.id)}" class="gaNotes" rows="3" maxlength="8000">${esc(state.notes[a.id] != null ? state.notes[a.id] : (a.notes || ''))}</textarea>
        <div class="gaNotesFoot"><button class="btn sm" type="button" data-notes-save="${esc(a.id)}">Save notes</button>
          <span class="hint" data-notes-said="${esc(a.id)}"></span></div>
      </td></tr>`).join('')}</tbody></table>
      <div class="foot">
        <button class="btn" id="gaBack" type="button">Back</button>
        <span class="spacer"></span>
        <button class="btn" id="gaPlanCancel" type="button">Cancel</button>
        <button class="btn primary" id="gaStart" type="button">${state.regrade ? 'Start regrading' : 'Start grading'} ${
          esc(n == null ? 'every submission' : plural(n, 'submission'))}</button>
      </div>`;
    const box = $('#gaInstr');
    const start = $('#gaStart');
    const late = $('#gaLate');
    wireNotes(dialog, cid, poolOf(plan, state));
    // Notes typed into an assignment's own box and not saved yet. They are
    // kept across Back, and saved before the run so it goes by them.
    const typedNotes = () => chosen.map(a => {
      const el = dialog.querySelector(`#gaNotes-${CSS.escape(String(a.id))}`);
      return el && el.value !== String(a.notes || '') ? { a, text: el.value } : null;
    }).filter(Boolean);
    $('#gaBack').onclick = () => {
      state.text = box.value;
      state.notes = Object.fromEntries(typedNotes().map(x => [x.a.id, x.text]));
      paintPick(dialog, cid, plan, state);
    };
    $('#gaPlanCancel').onclick = () => closeModal();

    /* Claude reads the box once per wording, a moment after typing stops.
       Start waits for that reading, so the run never goes by words nobody
       has seen understood. The server keeps the reading per wording and the
       run uses the same one. */
    let timer = null, seq = 0;
    const paintReading = r => {
      const cls = r.source === 'phrases' ? 'warn' : r.scope === 'none' || r.source === 'empty' ? '' : 'good';
      late.className = 'gaLate ' + cls;
      late.innerHTML = `<b>${esc(r.summary || '')}</b>${r.why
        ? `<span class="gaWhyRead">Claude's reading: ${esc(r.why)}</span>` : ''}${
        r.source === 'claude' ? '<span class="gaWhyRead">Not what you meant? Reword it and it is read again.</span>' : ''}`;
    };
    const readNow = async () => {
      const text = box.value.trim();
      const mine = ++seq;
      if (!text) {
        paintReading({ source: 'empty', summary: "No instructions for this run. Each assignment goes by its own notes and the syllabus." });
        start.disabled = false;
        return;
      }
      start.disabled = true;
      late.className = 'gaLate';
      late.textContent = 'Claude is reading your instructions for anything about late work…';
      try {
        const { job } = await api(base(cid) + '/read', { body: { text } });
        const info = await pollJob(job);
        if (mine !== seq || !dialog.isConnected) return;
        if (!info || info.state !== 'done') throw new Error((info && info.error) || 'no answer');
        paintReading(info.result || {});
      } catch (err) {
        if (mine !== seq || !dialog.isConnected) return;
        paintReading({ source: 'phrases', summary: 'Could not ask Claude (' + firstLine(err.message)
          + '). The built-in phrase rules will decide the late penalty.' });
      }
      start.disabled = false;
    };
    box.oninput = () => {
      state.text = box.value;
      start.disabled = true;
      seq++;
      late.className = 'gaLate';
      late.textContent = 'Waiting for you to finish typing…';
      clearTimeout(timer);
      timer = setTimeout(readNow, 900);
    };
    start.onclick = async () => {
      if (start.disabled) return;
      clearTimeout(timer);
      const text = box.value.trim();
      start.disabled = true;
      for (const { a, text: note } of typedNotes()) {
        try {
          const out = await api(base(cid) + '/notes', { body: { assignment_id: String(a.id), text: note } });
          a.notes = out.notes;
        } catch (err) {
          setStatus(`Not started: the notes for ${a.name} could not be saved (${firstLine(err.message)})`, 'err');
          start.disabled = false;
          return;
        }
      }
      if (!dialog.isConnected) return;          // cancelled while they saved
      closeModal();
      startRun(cid, ids, n, chosen.length, text, state.regrade);
    };
    readNow();
    box.focus();
  }

  function notesButton(a) {
    const has = !!String(a.notes || '').trim();
    return `<button class="btn sm${has ? ' on' : ''}" type="button" data-notes-open="${esc(a.id)}"
      aria-expanded="false" title="${esc(has ? clip(a.notes, 300) : 'No instructions of its own yet')}">${
      has ? 'Edit notes' : 'Add notes'}</button>`;
  }

  function wireNotes(host, cid, rows) {
    host.querySelectorAll('[data-notes-open]').forEach(b => {
      b.onclick = () => {
        const row = host.querySelector(`[data-notes-for="${CSS.escape(b.dataset.notesOpen)}"]`);
        if (!row) return;
        row.hidden = !row.hidden;
        b.setAttribute('aria-expanded', String(!row.hidden));
        if (!row.hidden) row.querySelector('textarea').focus();
      };
    });
    host.querySelectorAll('[data-notes-save]').forEach(b => {
      b.onclick = async () => {
        const aid = b.dataset.notesSave;
        const box = host.querySelector(`#gaNotes-${CSS.escape(aid)}`);
        const note = host.querySelector(`[data-notes-said="${CSS.escape(aid)}"]`);
        b.disabled = true;
        try {
          const out = await api(base(cid) + '/notes', { body: { assignment_id: aid, text: box.value } });
          const a = rows.find(x => String(x.id) === String(aid));
          if (a) a.notes = out.notes;
          const open = host.querySelector(`[data-notes-open="${CSS.escape(aid)}"]`);
          if (open && a) {
            const tmp = document.createElement('div');
            tmp.innerHTML = notesButton(a);
            open.replaceWith(tmp.firstElementChild);
            wireNotes(host, cid, rows);
          }
          const preview = host.querySelector(`[data-notes-preview="${CSS.escape(aid)}"]`);
          if (preview && a) preview.textContent = String(a.notes || '').trim() ? clip(a.notes, 90) : 'none';
          if (note) note.textContent = 'Saved to the assignment.';
        } catch (err) {
          if (note) note.textContent = 'Could not save: ' + firstLine(err.message);
        } finally {
          b.disabled = false;
        }
      };
    });
  }

  function skippedList(skipped) {
    if (!skipped.length) return '';
    return `<details class="gaSkipped"><summary>${plural(skipped.length, 'assignment')}
        left out</summary><ul>${skipped.map(a => `<li><b>${esc(a.name)}</b>
        <span class="muted">· ${esc(a.skip)}</span></li>`).join('')}</ul></details>`;
  }

  function startRun(cid, ids, n, m, instructions, regrade) {
    const still = pageGuard();
    const after = () => {
      if (stillHere(cid)) load(cid);
      else if (still()) location.hash = `#/c/${cid}/grade/all`;
      // Somewhere else by now, perhaps mid-sentence: say it, don't go there.
      else setStatus('Grade all finished. The grades are in the review queue under Grade.', 'ok');
    };
    runJob(`${regrade ? 'Grade all, regrading' : 'Grade all'}: ${howMany(n, m)}`,
      () => api(base(cid) + '/run', { body: { assignment_ids: ids, instructions: instructions || '',
                                              regrade: !!regrade } }),
      after,
      { stoppable: true, autoClose: r => !(r && r.failed && r.failed.length) });
  }

  /* =========================================================== the queue */
  async function openGradeAll(courseId) {
    const cid = String(courseId);
    S.ga.cid = cid;
    if (S.ga.filter == null) {
      try { S.ga.filter = localStorage.getItem(FILTER_KEY) || null; } catch (_) { S.ga.filter = null; }
    }
    if (S.ga.sort == null) {
      let saved = null;
      try { saved = localStorage.getItem(SORT_KEY); } catch (_) { /* private mode */ }
      S.ga.sort = SORTS.some(o => o.id === saved) ? saved : 'last';
    }
    showView('area');
    await courseCrumbs(cid, [{ label: 'Grade', href: `#/c/${cid}/grade` }, { label: 'Grade all' }]);
    if (!stillHere(cid)) return;
    $('#headerActions').innerHTML = '';
    if (typeof areaTabs === 'function') areaTabs([], null, null);
    areaHead('Grade all', 'Loading the review queue…');
    $('#areaBody').innerHTML = '<div id="gaCarry" class="gaCarry" aria-live="polite"></div>'
      + '<div id="gaQueue" class="gaQueue"></div>';
    onLeave(() => { S.ga.cid = null; S.ga.data = null; });
    if (typeof loadNicks === 'function') await loadNicks();
    await load(cid);
    carry(cid, false);
  }

  /* The other computer's progress: its queue, then each assignment's drafts.
     Quiet, in a line above the queue rather than a dialog, because most of
     the time there is nothing new and the queue on screen is already right. */
  async function carry(cid, force) {
    const line = () => $('#gaCarry');
    const say = (html, cls) => { const el = line(); if (el) { el.className = 'gaCarry ' + (cls || ''); el.innerHTML = html; } };
    say('Checking your other computer for Grade all progress…', 'busy');
    let info;
    try {
      const { job } = await api(base(cid) + '/carry', { body: { force: !!force } });
      info = await pollJob(job, i => { if (stillHere(cid) && i.message) say(esc(i.message) + '…', 'busy'); });
    } catch (err) {
      if (stillHere(cid)) say('Could not check your other computer: ' + esc(firstLine(err.message)), 'warn');
      return;
    }
    if (!stillHere(cid)) return;
    if (!info || info.state !== 'done') {
      say('Could not check your other computer: ' + esc((info && info.error) || 'no answer'), 'warn');
      return;
    }
    const r = info.result || {};
    let held = false;
    if (r.queue && JSON.stringify(r.queue) !== JSON.stringify(S.ga.data)) {
      // Someone typing in a comment keeps what they typed: offer the new
      // state instead of drawing it over them.
      const busy = document.activeElement && $('#gaQueue')
        && $('#gaQueue').contains(document.activeElement)
        && /^(TEXTAREA|INPUT)$/.test(document.activeElement.tagName);
      if (busy) held = true;
      else { S.ga.data = r.queue; paint(cid); }
    }
    const bits = [];
    if ((r.picked_up || []).length) bits.push(`Picked up the other computer's grading for ${esc(r.picked_up.join(', '))}.`);
    if ((r.synced || []).length) bits.push(`Synced ${esc(r.synced.join(', '))} here for the first time.`);
    const split = (r.diverged || []).map(d => `<a href="#/c/${esc(cid)}/a/${esc(d.id)}">${esc(d.name)}</a>`);
    const bad = (r.failed || []).map(f => `${esc(f.name)} (${esc(f.error)})`);
    if (split.length) {
      say(`Both computers have unsent grading for ${split.join(', ')}. Open ${split.length === 1 ? 'it' : 'each'}
        to choose which to keep; nothing was overwritten.` + (bits.length ? ' ' + bits.join(' ') : ''), 'warn');
    } else if (bad.length || r.did === 'error') {
      say((bits.length ? bits.join(' ') + ' ' : '') + 'Could not bring everything in step with your other computer: '
        + esc(bad.join('; ') || r.error || ''), 'warn');
    } else if (bits.length) {
      say(bits.join(' ') + (held ? ' <button class="btn sm" type="button" id="gaCarryShow">Show it</button>' : ''), 'good');
      const show = $('#gaCarryShow');
      if (show) show.onclick = () => { S.ga.data = r.queue; paint(cid); show.remove(); };
    } else {
      say(`In step with your other computer. <button class="btn sm" type="button" id="gaCarryAgain">Check again</button>`);
      const again = $('#gaCarryAgain');
      if (again) again.onclick = () => carry(cid, true);
    }
  }

  async function load(cid) {
    let data;
    try {
      data = await api(base(cid));
    } catch (err) {
      if (stillHere(cid)) {
        $('#gaQueue').innerHTML = `<div class="callout bad">The review queue could not be
          read: ${esc(firstLine(err.message))}</div>`;
      }
      return;
    }
    if (!stillHere(cid)) return;
    S.ga.data = data;
    paint(cid);
  }

  function rowsOf(a) {
    const f = FILTERS.find(x => x.id === S.ga.filter) || FILTERS[FILTERS.length - 1];
    const q = (S.ga.query || '').trim().toLowerCase();
    return (a.students || []).filter(r => (!f.states || f.states.includes(r.state))
      && (!q || studentLabel(r).toLowerCase().includes(q))).sort(orderBy(S.ga.sort));
  }

  /* Last name from Canvas's "Last, First" when there is one, else the last
     word of the name. */
  function lastKey(r) {
    const sortable = String(r.sortable_name || '');
    if (sortable.includes(',')) return sortable.toLowerCase();
    const words = String(r.name || '').trim().split(/\s+/);
    return (words.pop() || '').toLowerCase() + ', ' + words.join(' ').toLowerCase();
  }
  const firstKey = r => String(studentLabel(r) || r.name || '').toLowerCase();
  const byLast = (a, b) => lastKey(a).localeCompare(lastKey(b));
  /* A missing score is not a zero: it sorts after every real grade, either way. */
  const pctOf = r => (r.score == null || !(+r.possible > 0)) ? null : r.score / r.possible;

  function orderBy(id) {
    const grade = dir => (a, b) => {
      const x = pctOf(a), y = pctOf(b);
      if (x == null || y == null) return (x == null) - (y == null) || byLast(a, b);
      return dir * (x - y) || byLast(a, b);
    };
    switch (id) {
      case 'last-desc': return (a, b) => byLast(b, a);
      case 'first': return (a, b) => firstKey(a).localeCompare(firstKey(b)) || byLast(a, b);
      case 'grade-desc': return grade(-1);
      case 'grade-asc': return grade(1);
      case 'flagged': return (a, b) => (!!b.flagged - !!a.flagged) || byLast(a, b);
      case 'late': return (a, b) => (!!b.late - !!a.late) || byLast(a, b);
      default: return byLast;
    }
  }

  function paint(cid) {
    const data = S.ga.data || {};
    const c = data.counts || {};
    const assignments = data.assignments || [];
    if (S.ga.filter == null || !FILTERS.some(f => f.id === S.ga.filter)) {
      S.ga.filter = c.review ? 'review' : 'all';
    }
    const when = data.finished_at ? `Last run ${fmtDate(data.finished_at)}`
      : data.started_at ? `Run started ${fmtDate(data.started_at)}` : '';
    areaHead('Grade all',
      'Approve each grade you have read. Only approved grades are pushed, and the push asks once for all of them.',
      `<button class="btn sm" id="gaMore" type="button">Grade all…</button>
       ${assignments.length ? '<button class="btn sm" id="gaClear" type="button">Clear the queue</button>' : ''}
       <button class="btn sm primary" id="gaPush" type="button" ${c.approved ? '' : 'disabled'}>Push ${
        plural(c.approved || 0, 'approved grade')}…</button>`);
    $('#gaMore').onclick = () => openGradeAllPlan(cid);
    const clearBtn = $('#gaClear');
    if (clearBtn) clearBtn.onclick = () => clearQueue(cid);
    $('#gaPush').onclick = () => openGaPush(cid);

    const host = $('#gaQueue');
    if (!assignments.length) {
      host.innerHTML = `<div class="gaEmpty">
        <p><b>Nothing in the queue.</b> Grade all syncs every assignment with work
          waiting, grades what is new or handed in again, and lists it here for you
          to read and approve.</p>
        <button class="btn primary" id="gaEmptyStart" type="button">Grade all…</button></div>`;
      $('#gaEmptyStart').onclick = () => openGradeAllPlan(cid);
      return;
    }

    const stat = (n, label, cls) => `<span class="gaStat ${cls || ''}"><b>${n || 0}</b> ${esc(label)}</span>`;
    const stats = `<div class="gaStats">
        ${stat(c.review, 'to review')}
        ${stat(c.approved, 'approved', 'good')}
        ${c.no_score || c.failed ? stat((c.no_score || 0) + (c.failed || 0), 'need you', 'warn') : ''}
        ${stat(c.on_canvas, 'on Canvas')}
        ${c.flagged ? stat(c.flagged, 'flagged', 'warn') : ''}
        <span class="gaStatNote">${esc(when)}${c.cost_usd ? ` · about $${(+c.cost_usd).toFixed(2)} in Claude calls` : ''}
          ${data.stopped ? ' · the last run was stopped' : ''}</span>
      </div>`;
    const counts = Object.fromEntries(FILTERS.map(f => [f.id,
      f.states ? f.states.reduce((t, s) => t + (c[s] || 0), 0) : (c.total || 0)]));
    const chips = `<div class="gaTools">
        <div class="chips" role="group" aria-label="Show">${FILTERS.map(f => `
          <button class="chip" type="button" data-ga-filter="${f.id}"
            aria-pressed="${S.ga.filter === f.id}">${esc(f.label)} <span class="muted">${counts[f.id]}</span></button>`).join('')}
        </div>
        <input type="search" id="gaSearch" placeholder="Find a student…" autocomplete="off"
          aria-label="Find a student" value="${esc(S.ga.query || '')}">
        <label class="gaSort">Sort
          <select id="gaSort" aria-label="Sort the students in each assignment">${SORTS.map(o => `
            <option value="${o.id}"${S.ga.sort === o.id ? ' selected' : ''}>${esc(o.label)}</option>`).join('')}
          </select></label>
      </div>`;

    const sections = assignments.map(a => section(cid, a)).filter(Boolean).join('');
    const read = data.reading && data.reading.summary
      ? `<p class="gaRunRead">${esc(data.reading.summary)}</p>` : '';
    const told = data.instructions
      ? `<details class="gaRunInstr"><summary>Instructions for the last run${
          data.reading && data.reading.scope === 'all' ? ' · late penalty waived' : ''}</summary>
          <p>${esc(data.instructions)}</p>${read}</details>` : '';
    host.innerHTML = stats + told + chips + (sections || `<p class="hint gaNone">No one here matches
      this filter.</p>`);
    wire(cid);
  }

  function section(cid, a) {
    const rows = rowsOf(a);
    const all = a.students || [];
    const n = s => all.filter(r => r.state === s).length;
    if (!rows.length && !a.error && !a.not_reached) return '';
    const easy = rows.filter(r => r.state === 'review' && !r.flagged && !r.conflict);
    return `<section class="gaAsg" data-aid="${esc(a.id)}">
      <div class="gaAsgHead">
        <h2>${esc(a.name)}</h2>
        <span class="muted">${a.due_at ? 'due ' + esc(fmtDate(a.due_at)) + ' · ' : ''}${
          n('review')} to review · ${n('approved')} approved · ${n('on_canvas')} on Canvas</span>
        <span class="spacer"></span>
        ${easy.length > 1 ? `<button class="btn sm" type="button" data-ga-bulk="${esc(a.id)}"
          title="Approve the grades shown here that carry no flag. Flagged ones still need you one at a time.">Approve the ${
          easy.length} unflagged shown</button>` : ''}
        <a class="btn sm" href="#/c/${esc(cid)}/a/${esc(a.id)}">Open the assignment</a>
      </div>
      ${a.error ? `<div class="callout bad">${esc(a.error)}</div>` : ''}
      ${blenderNote(a.blender)}
      ${a.not_reached ? `<div class="callout">${plural(a.not_reached, 'submission')} here
        ${a.not_reached === 1 ? 'was' : 'were'} not graded before the run stopped. Grade all
        again picks ${a.not_reached === 1 ? 'it' : 'them'} up.</div>` : ''}
      ${rows.map(r => card(cid, a, r)).join('')}
    </section>`;
  }

  /* What the Blender pass did for this assignment, when it matters: a .blend
     that was not read was graded from screenshots, and that is worth knowing
     before approving its grades. */
  function blenderNote(b) {
    if (!b) return '';
    if (b.missing) {
      return `<div class="callout bad">Blender is not on this computer, so ${plural(b.students || 0, '.blend submission')}
        here ${(b.students || 0) === 1 ? 'was' : 'were'} graded from screenshots only. Install Blender (or set
        <code>blender_path</code> in config.json), then run Grade all again.</div>`;
    }
    if (b.error) return `<div class="callout bad">The Blender pass failed (${esc(b.error)}), so .blend files
      here were graded from screenshots only.</div>`;
    if (b.failed) return `<div class="callout">${plural(b.failed, '.blend file')} here could not be read by
      Blender; those students were graded from their screenshots.</div>`;
    return '';
  }

  /* Outside links a student posted in the comment box. Not fetched by the
     Studio; here to click. Only http(s), and opened away from this page. */
  function linksBox(r) {
    const links = (r.comment_links || []).filter(u => /^https?:\/\//i.test(u));
    if (!links.length) return '';
    return `<p class="gaLinks">Links in their comment, not opened by the grader: ${links.map(u =>
      `<a href="${esc(u)}" target="_blank" rel="noopener noreferrer">${esc(clip(u, 70))}</a>`).join(' · ')}</p>`;
  }

  function scoreText(r) {
    if (r.score == null) return '<span class="gaScore none">no score</span>';
    // Grades this app posts are whole points, so 16.5 earned posts as 17.
    const moved = r.earned != null && Math.abs(r.score - r.earned) >= 0.005;
    const why = r.late_points || r.curved
      ? `earned ${esc(num(r.earned))}${r.late_points ? `, late −${esc(num(r.late_points))}` : ''}${r.curved ? ', curved' : ''}`
      : `rounded from ${esc(num(r.earned))}`;
    const adj = moved ? `<small class="gaAdj" title="${esc(r.late_note || '')}">${why}</small>` : '';
    return `<span class="gaScore">${esc(num(r.score))}<small> / ${esc(num(r.possible))}</small></span>${adj}`;
  }

  function tags(r) {
    const out = [];
    const graded = r.state === 'review' || r.state === 'approved';
    if (r.resubmitted) out.push('<span class="pill warn">resubmitted</span>');
    if (r.by_comment) out.push('<span class="pill warn" title="Some or all of the work was posted in the comment box on the submission. It was graded; the comment asks them to use the submission box next time.">work in a comment</span>');
    if (r.late) out.push(`<span class="pill" title="${esc(r.late_note)}">late</span>`);
    if (graded && r.flagged && r.why) out.push(`<span class="pill warn" title="${esc(r.why)}">flagged: ${esc(clip(r.why, 60))}</span>`);
    else if (graded && r.flagged && !r.overlap_with.length) out.push('<span class="pill warn">flagged</span>');
    if (r.overlap_with && r.overlap_with.length) {
      out.push(`<span class="pill warn">shares wording with ${esc(r.overlap_with.join(', '))}</span>`);
    }
    if (r.conflict) out.push('<span class="pill warn" title="Canvas holds a different score. Open the assignment to settle it.">Canvas differs</span>');
    if (r.source === 'human') out.push('<span class="pill">edited by you</span>');
    if (r.confidence === 'low' && r.score != null) out.push('<span class="pill">low confidence</span>');
    return out.join(' ');
  }

  const clip = (s, n) => { s = String(s || ''); return s.length > n ? s.slice(0, n - 1) + '…' : s; };

  function head(cid, a, r) {
    const open = `<a class="btn sm" href="#/c/${esc(cid)}/a/${esc(a.id)}/s/${esc(r.user_id)}"
      title="The full student page: their work, every flag, Ask, the late slider">Open</a>`;
    let act = '';
    if (r.state === 'review') {
      act = `<button class="btn sm primary" type="button" data-ga-act="approve">Approve</button>`;
    } else if (r.state === 'approved') {
      act = `<span class="pill good">Approved</span>
        <button class="btn sm" type="button" data-ga-act="unapprove">Undo</button>`;
    } else if (r.state === 'on_canvas') {
      act = '<span class="pill good">On Canvas</span>';
    } else if (r.state === 'failed') {
      act = '<span class="pill warn">grading failed</span>';
    } else {
      act = '<span class="pill warn">needs you</span>';
    }
    return `<div class="gaWho"><b>${esc(studentLabel(r))}</b> ${tags(r)}</div>
      <div class="gaRight">${scoreText(r)} ${act} ${open}</div>`;
  }

  function card(cid, a, r) {
    const crit = (a.rubric || []);
    const editable = r.state === 'review' || r.state === 'approved';
    let body = '';
    if (r.state === 'no_score' || r.state === 'failed') {
      const reason = String(r.unscored_reason || r.why || 'No score was drafted').replace(/[.\s]+$/, '');
      body = `<p class="gaWhy">${esc(reason)}. Open the student page to grade this one.</p>${linksBox(r)}`;
    } else if (r.state === 'on_canvas') {
      body = '';
    } else {
      const rubricRows = crit.map(c => {
        const v = r.scores[c.id];
        const why = (r.rationales || {})[c.id] || '';
        return `<tr>
          <td>${esc(c.label)}</td>
          <td class="num"><input type="number" class="gaCrit" data-cid="${esc(c.id)}"
            min="0" max="${esc(c.points)}" step="0.5" value="${v == null ? '' : esc(v)}"
            ${c.locked || !editable ? 'disabled' : ''} aria-label="${esc(c.label)} points">
            <span class="muted">/ ${esc(num(c.points))}</span></td>
          <td class="gaRat">${esc(why)}</td></tr>`;
      }).join('');
      const brief = crit.map(c => `${c.label}: ${num(r.scores[c.id]) || '–'}/${num(c.points)}`).join(' · ');
      body = `
        <label class="gaLbl" for="gaC-${esc(a.id)}-${esc(r.user_id)}">Comment to the student</label>
        <textarea id="gaC-${esc(a.id)}-${esc(r.user_id)}" class="gaComment" rows="2"
          ${editable ? '' : 'disabled'}>${esc(r.comment)}</textarea>
        <label class="gaSend"><input type="checkbox" class="gaPost" ${r.post_comment ? 'checked' : ''}
          ${editable && r.comment ? '' : 'disabled'}> Send this comment with the grade</label>
        ${crit.length ? `<details class="gaRubric"><summary>${esc(clip(brief, 140))}</summary>
          <table><thead><tr><th>Criterion</th><th class="num">Points</th><th>Why</th></tr></thead>
          <tbody>${rubricRows}</tbody></table></details>` : ''}
        ${r.flags && r.flags.length ? `<p class="gaFlags">${r.flags.map(f => esc(f)).join(' · ')}</p>` : ''}
        ${linksBox(r)}`;
    }
    return `<article class="gaRow is-${esc(r.state)}" data-aid="${esc(a.id)}" data-uid="${esc(r.user_id)}">
      <div class="gaHead">${head(cid, a, r)}</div>
      ${body ? `<div class="gaBody">${body}</div>` : ''}
    </article>`;
  }

  function findRow(aid, uid) {
    const a = ((S.ga.data || {}).assignments || []).find(x => String(x.id) === String(aid));
    const r = a && (a.students || []).find(x => String(x.user_id) === String(uid));
    return { a, r };
  }

  function wire(cid) {
    const host = $('#gaQueue');
    host.querySelectorAll('[data-ga-filter]').forEach(b => {
      b.onclick = () => {
        S.ga.filter = b.dataset.gaFilter;
        try { localStorage.setItem(FILTER_KEY, S.ga.filter); } catch (_) { /* private mode */ }
        paint(cid);
      };
    });
    const sortBox = $('#gaSort');
    if (sortBox) {
      sortBox.onchange = () => {
        S.ga.sort = sortBox.value;
        try { localStorage.setItem(SORT_KEY, S.ga.sort); } catch (_) { /* private mode */ }
        paint(cid);
        const again = $('#gaSort');
        if (again) again.focus();
      };
    }
    const search = $('#gaSearch');
    if (search) {
      search.oninput = () => {
        S.ga.query = search.value;
        const at = search.selectionStart;
        paint(cid);
        const again = $('#gaSearch');
        if (again) { again.focus(); try { again.setSelectionRange(at, at); } catch (_) { /* ignore */ } }
      };
    }
    host.querySelectorAll('[data-ga-bulk]').forEach(b => {
      b.onclick = () => {
        const aid = b.dataset.gaBulk;
        const a = (S.ga.data.assignments || []).find(x => String(x.id) === String(aid));
        const uids = rowsOf(a).filter(r => r.state === 'review' && !r.flagged && !r.conflict)
          .map(r => r.user_id);
        approve(cid, [{ assignment_id: aid, user_ids: uids }], true, b);
      };
    });
    host.querySelectorAll('.gaRow').forEach(row => wireRow(cid, row));
  }

  function wireRow(cid, row) {
    const aid = row.dataset.aid, uid = row.dataset.uid;
    row.querySelectorAll('[data-ga-act]').forEach(b => {
      b.onclick = () => approve(cid, [{ assignment_id: aid, user_ids: [uid] }],
        b.dataset.gaAct === 'approve', b);
    });
    const comment = row.querySelector('.gaComment');
    if (comment) {
      comment.onchange = () => save(cid, aid, uid, { comment: comment.value }, row);
    }
    const post = row.querySelector('.gaPost');
    if (post) post.onchange = () => save(cid, aid, uid, { post_comment: post.checked }, row);
    const crits = [...row.querySelectorAll('.gaCrit')];
    crits.forEach(input => {
      input.onchange = () => {
        const max = +input.max;
        let v = +input.value;
        if (!isFinite(v) || input.value === '') v = 0;
        v = Math.max(0, isFinite(max) && max > 0 ? Math.min(max, v) : v);
        input.value = v;
        const scores = {};
        crits.filter(i => !i.disabled).forEach(i => { scores[i.dataset.cid] = +i.value || 0; });
        save(cid, aid, uid, { scores }, row);
      };
    });
  }

  /* The approved card leaves and the next one slides under the pointer, so the
     second half of a double-click would approve a student nobody has read. */
  let settled = 0;
  async function approve(cid, items, reviewed, btn) {
    if (Date.now() < settled) return;
    if (btn) btn.disabled = true;
    const pane = $('#viewArea');
    const y = pane ? pane.scrollTop : 0;
    try {
      // A comment still on its way to disk is part of what was read.
      await Promise.allSettled([...saving]);
      items = items.map(it => ({ ...it, seen: Object.fromEntries(it.user_ids.map(uid => {
        const { r } = findRow(it.assignment_id, uid);
        return [uid, r ? { score: r.score, comment: r.comment || '' } : null];
      })) }));
      const out = await api(base(cid) + '/approve', { body: { items, reviewed } });
      if (!stillHere(cid)) return;
      S.ga.data = out.queue;
      paint(cid);
      settled = Date.now() + 600;
      if (pane) pane.scrollTop = y;
      const n = out.marked || 0;
      const changed = out.changed || [];
      if (changed.length) {
        setStatus(`${n ? `${plural(n, 'grade')} approved. ` : ''}${changed.length === 1
          ? `${studentLabel(changed[0])}'s grade` : `${changed.length} grades`
        } changed since this page loaded. Read the new version, then approve.`, 'err');
        return;
      }
      setStatus(reviewed ? `${plural(n, 'grade')} approved` : 'approval taken back', 'ok');
      // Keyboard flow: the next grade waiting gets the focus.
      const next = $('#gaQueue .gaRow.is-review [data-ga-act="approve"]');
      if (next && reviewed) next.focus({ preventScroll: true });
    } catch (err) {
      if (btn) btn.disabled = false;
      setStatus('Could not approve: ' + firstLine(err.message), 'err');
    }
  }

  /* A hand edit goes through the same call as the student page, so the
     late penalty and any curve are worked out again on the server. */
  const saving = new Set();
  function save(...args) {
    const p = saveNow(...args).finally(() => saving.delete(p));
    saving.add(p);
    return p;
  }

  async function saveNow(cid, aid, uid, changes, row) {
    try {
      await api(`/a/${encodeURIComponent(cid)}/${encodeURIComponent(aid)}/student/${encodeURIComponent(uid)}`,
        { body: changes });
      const data = await api(base(cid));
      if (!stillHere(cid)) return;
      S.ga.data = data;
      repaintRow(cid, aid, uid, row);
      repaintCounts(cid);
      setStatus('saved here · nothing sent to Canvas', 'ok');
    } catch (err) {
      setStatus('Could not save: ' + firstLine(err.message), 'err');
    }
  }

  /* While someone is typing in the row, only its head is redrawn, so the
     cursor stays where it was. */
  function repaintRow(cid, aid, uid, row) {
    const { a, r } = findRow(aid, uid);
    if (!a || !r || !row || !row.isConnected) return;
    if (row.contains(document.activeElement)) {
      row.querySelector('.gaHead').innerHTML = head(cid, a, r);
      row.className = `gaRow is-${r.state}`;
      row.querySelectorAll('.gaHead [data-ga-act]').forEach(b => {
        b.onclick = () => approve(cid, [{ assignment_id: aid, user_ids: [uid] }],
          b.dataset.gaAct === 'approve', b);
      });
      const post = row.querySelector('.gaPost');
      if (post) post.disabled = !r.comment;
      return;
    }
    const tmp = document.createElement('div');
    tmp.innerHTML = card(cid, a, r);
    const fresh = tmp.firstElementChild;
    const details = row.querySelector('details.gaRubric');
    if (details && details.open) { const d = fresh.querySelector('details.gaRubric'); if (d) d.open = true; }
    row.replaceWith(fresh);
    wireRow(cid, fresh);
  }

  function repaintCounts(cid) {
    const c = (S.ga.data || {}).counts || {};
    const push = $('#gaPush');
    if (push) {
      push.disabled = !c.approved;
      push.textContent = `Push ${plural(c.approved || 0, 'approved grade')}…`;
    }
  }

  async function clearQueue(cid) {
    const ok = window.confirm('Clear the review queue? Grades already drafted stay on '
      + 'each assignment and nothing is sent to Canvas. Only this list is emptied.');
    if (!ok) return;
    try {
      await api(base(cid) + '/clear', { body: {} });
      if (stillHere(cid)) await load(cid);
      setStatus('review queue cleared · no grades changed', 'ok');
    } catch (err) {
      setStatus('Could not clear the queue: ' + firstLine(err.message), 'err');
    }
  }

  /* ============================================================ the push */
  function openGaPush(cid) {
    const c = (S.ga.data || {}).counts || {};
    const ticked = ((S.ga.data || {}).assignments || []).reduce((t, a) => t
      + (a.students || []).filter(r => r.state === 'approved' && r.post_comment && r.comment).length, 0);
    openModal(`
      <h3>Push ${plural(c.approved || 0, 'approved grade')} to Canvas</h3>
      <div class="sub">Only grades you approved are in this push. The plan below is
        worked out read-only; nothing reaches Canvas until you press <b>Post for real</b>
        and confirm once for every assignment.</div>
      <label class="fieldLabel" for="gaComments" style="margin:12px 0 6px">Comments to Canvas</label>
      <select id="gaComments" style="margin-bottom:12px">
        <option value="selected" selected>Only comments marked "Send" (${ticked})</option>
        <option value="none">Don't post comments (scores only)</option>
        <option value="all">Every approved student's comment</option>
      </select>
      <label class="pushWhy"><input type="checkbox" id="gaWhy">
        Include justifications on each rubric row and quiz question</label>
      <p class="hint" style="margin:2px 0 12px">Students can read anything written into a
        rubric row, so the reasons stay here unless you tick this.</p>
      <div class="log" id="gaPushLog">Working out what would be written…</div>
      <div class="foot">
        <span class="spacer"></span>
        <button class="btn" id="gaPushCancel" type="button">Cancel</button>
        <button class="btn danger" id="gaPushGo" type="button" disabled>Post for real</button>
      </div>`, { label: 'Push approved grades', noEscape: true });
    $('#gaPushCancel').onclick = () => closeModal();
    const opts = () => ({ comments: ($('#gaComments') || {}).value || 'selected',
      justifications: !!($('#gaWhy') || {}).checked });
    const box = $('#gaPushLog');
    let planSeq = 0;                    // a slower plan for the old ticks is dropped
    const plan = async () => {
      const seq = ++planSeq;
      $('#gaPushGo').disabled = true;
      box.textContent = 'Working out what would be written…';
      try {
        const { job } = await api(base(cid) + '/push', { body: { dry_run: true, ...opts() } });
        const info = await pollJob(job);
        if (seq !== planSeq || !box.isConnected) return;
        const out = box;
        if (!info || info.state !== 'done') { out.textContent = 'Failed: ' + ((info && info.error) || 'no answer'); return; }
        const r = info.result || {};
        out.textContent = planText(r);
        $('#gaPushGo').disabled = !r.would_post;
      } catch (err) {
        if (seq === planSeq) box.textContent = 'Failed: ' + err.message;
      }
    };
    $('#gaComments').onchange = plan;
    $('#gaWhy').onchange = plan;
    plan();

    $('#gaPushGo').onclick = () => {
      const o = opts();
      runJobConfirmed('Pushing approved grades to Canvas',
        token => api(base(cid) + '/push', { body: { dry_run: false, ...o, confirm: token } }),
        r => {
          const posted = (r && r.posted) || 0, bad = (r && r.failed) || 0;
          setStatus(`pushed ${plural(posted, 'grade')}` + (bad ? `, ${bad} failed` : '')
            + (posted ? ' · students can see them' : ''), bad ? 'err' : 'ok');
          if (stillHere(cid)) load(cid);
        },
        { title: 'Push the approved grades to Canvas?',
          verb: 'Post grades',
          note: (o.comments === 'all' ? 'Every approved comment will be written as well.'
            : o.comments === 'selected' ? 'Only comments marked "Send" will be written.'
              : 'Scores only, no comments.')
            + (o.justifications ? ' Your justifications go on each rubric row.' : ' Your justifications stay here.')
            + ' Students can see these grades as soon as they are posted.',
          autoClose: r => !(r && r.failed) });
    };
  }

  function planText(r) {
    const lines = [
      r.comment_mode === 'all' ? 'SCORES + ALL COMMENTS'
        : r.comment_mode === 'selected' ? `SCORES + ${r.comments_n || 0} MARKED COMMENT${(r.comments_n || 0) === 1 ? '' : 'S'}`
          : 'SCORES ONLY (no comments)',
      r.justifications ? 'JUSTIFICATIONS INCLUDED - students will see them on the rubric'
        : 'Justifications stay here (not sent)',
      `WILL WRITE ${r.would_post || 0}`,
    ];
    for (const a of r.assignments || []) {
      lines.push('', `${a.name}:`);
      for (const s of a.would_post) {
        lines.push(`  ${studentLabel(s)}: ${s.score}`
          + (s.curved_by ? `   (${s.earned} earned ${s.curved_by > 0 ? '+' : ''}${s.curved_by})` : '')
          + (s.clear_late ? "   (clears Canvas's late cut first)" : '')
          + (s.comment ? '   + comment' : s.comment_already ? '   (comment already sent, not repeated)' : ''));
      }
      for (const s of a.unchanged) lines.push(`  ${studentLabel(s)}: ${s.score}   (already on Canvas, nothing sent)`);
      for (const s of a.skipped) lines.push(`  HELD BACK ${studentLabel(s)}: ${s.why}`);
      if (a.rubric_note) lines.push('  NOTE: ' + a.rubric_note);
      if (a.late_note) lines.push('  NOTE: ' + a.late_note);
    }
    if (!(r.assignments || []).length) lines.push('', 'Nothing approved is waiting to go to Canvas.');
    return lines.join('\n');
  }

  Object.assign(window, { openGradeAll, openGradeAllPlan });
})();
