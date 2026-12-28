/* CourseForge Studio - the desk's screens for one course: what looks wrong in
   the gradebook, publisher grades, final grades, the roster report, contact by
   week, outcomes, and whether the course is ready to open.

   Each reads the last copy of the course and says how old it is. The few that
   write to Canvas go through the same confirmation as everything else. */
(function () {
  'use strict';

  const { open, broke, sweep, plural, day, ago, options, field, file, post, said, cap } = window.desk;
  const body = () => $('#areaBody');

  /* One of these screens: heading, trail, and the course's own data. A course
     that was never read is read now, once, and then shown. */
  function screen(id, label, hint, actions, path, draw) {
    async function start(cid, rest, tried) {
      const still = open(label, hint, `<span class="hint" id="dkRead" role="status"></span>${actions ? actions(cid) : ''}
        <button class="btn" id="dkAgain" type="button" title="Read this class from Canvas again. Only reads.">Read again</button>`);
      areaTabs([]);
      courseCrumbs(cid, [{ label }]);
      const again = () => start(cid, rest);
      $('#dkAgain').onclick = () => sweep(cid, (got, err) => { if (!err && still()) again(); });
      let d;
      try { d = await api(`/desk/c/${cid}/${path}`); }
      catch (err) {
        if (!still()) return;
        if (err.status === 409 && !tried) {
          body().innerHTML = '<p class="dkLead">Reading this class from Canvas for the first time. It only reads.</p>';
          await sweep(cid, (got, bad) => { if (still()) { if (bad) broke(bad, again); else start(cid, rest, true); } });
        } else broke(err, again);
        return;
      }
      if (!still()) return;
      $('#dkRead').textContent = d.at ? 'Canvas read ' + ago(d.at) : '';
      draw(d, cid, rest || [], again, still);
    }
    registerArea({ id, label, zone: 'desk', open: (cid, rest) => start(cid, rest) });
  }
  const reread = again => { again(); if (window.shell) window.shell.refresh(); };
  const student = (uid, name) => `<a href="#/student/${esc(uid)}">${esc(name)}</a>`;

  /* ----------------------------------------------------- gradebook check */
  const LEVEL = { fix: ['Fix these', 'warn'], look: ['Worth a look', ''], know: ['Good to know', ''] };
  screen('check', 'Gradebook check', 'What a student or a grade audit would catch, before they do.', null, 'gradebook', (d, cid, rest, again, still) => {
    if (rest[0] === 'quiz' && rest[1]) return drawQuiz(cid, rest[1], still);
    const top = Math.max(1, ...(d.spread || []).map(s => s.n));
    const found = d.findings || [];
    body().innerHTML = `<div class="dkCols"><div>${Object.entries(LEVEL).map(([lv, [name]]) => {
      const rows = found.filter(f => f.level === lv);
      return rows.length ? `<section class="dkGroup ${lv === 'fix' ? 'now' : ''}"><h2>${name}</h2>${rows.map(findingHtml).join('')}</section>` : '';
    }).join('') || '<p class="dkLead">Nothing looks wrong.</p>'}</div>
      <div class="dkSide"><section class="dkCard"><h2>How the class stands</h2>
        <p>${d.average == null ? 'No scores yet.' : `Average ${num(d.average)}% across ${plural(d.students, 'student')}.`}</p>
        <table class="dkSpread"><caption class="srOnly">Students at each letter</caption><tbody>${(d.spread || []).map(s => `<tr><th scope="row">${esc(s.letter)}</th>
          <td><span class="bar" style="width:${Math.round(100 * s.n / top)}%"></span></td><td class="num">${s.n}</td></tr>`).join('')}</tbody></table>
        <div class="row">${file(`c/${cid}/gradebook.csv`, 'Save the gradebook')}<a class="btn" href="${esc(d.url)}" target="_blank" rel="noopener">Open in Canvas</a></div></section>
        ${(d.quizzes || []).length ? `<section class="dkCard"><h2>Quiz questions</h2><p class="hint">See which ones the class missed, and which may be keyed wrong.</p>
          <ul class="dkPlain">${d.quizzes.map(q => `<li><a href="#/c/${esc(cid)}/check/quiz/${esc(q.id)}">${esc(q.name)}</a></li>`).join('')}</ul></section>` : ''}</div></div>`;
    body().querySelectorAll('[data-zero]').forEach(b => { b.onclick = () => {
      const f = found.find(x => x.id === b.dataset.id), how = b.dataset.zero;
      runJobConfirmed(how === 'excuse' ? 'Excusing the class' : 'Clearing the zeros', token => api(`/desk/c/${cid}/zeros`, { body: { how, assignment_id: f.assignment_id, user_ids: f.people.map(p => p.user_id), confirm: token || undefined } }),
        got => { setStatus(got.message, 'ok'); reread(again); }, { verb: how === 'excuse' ? 'Excuse them' : 'Clear the zeros', title: 'Change these scores?', autoClose: true });
    }; });
    body().querySelectorAll('[data-show]').forEach(b => { b.onclick = () => runJobConfirmed('Posting the grades',
      token => api(`/desk/c/${cid}/show`, { body: { assignment_id: b.dataset.show, confirm: token || undefined } }),
      got => { setStatus(got.message, 'ok'); reread(again); }, { verb: 'Show the grades', title: 'Show students these grades?', autoClose: true }); });

    function findingHtml(f) {
      const acts = [];
      if (f.kind === 'class_zero') acts.push(`<button class="btn sm" type="button" data-zero="excuse" data-id="${esc(f.id)}">Excuse them…</button>`,
        `<button class="btn sm" type="button" data-zero="clear" data-id="${esc(f.id)}">Clear the zeros…</button>`);
      if (f.kind === 'hidden') acts.push(`<button class="btn sm" type="button" data-show="${esc(f.assignment_id)}">Show the grades…</button>`);
      if (f.kind === 'publisher') acts.push(`<a class="btn sm" href="#/c/${esc(cid)}/publisher">Compare them</a>`);
      if (f.assignment_id) acts.push(`<a class="btn sm" href="#/c/${esc(cid)}/a/${esc(f.assignment_id)}">Open the work</a>`);
      return `<article class="dkFind"><h3>${esc(f.title)}</h3><p>${esc(f.detail)}</p>
        ${(f.items || []).length ? `<details><summary>Which assignments</summary><ul class="dkPlain">${f.items.map(i => `<li>${esc(i)}</li>`).join('')}</ul></details>` : ''}
        ${(f.people || []).length ? `<details><summary>${plural(f.people.length, 'student')}</summary><p class="dkNames">${f.people.map(p => student(p.user_id, p.name)).join(', ')}</p></details>` : ''}
        ${acts.length ? `<div class="row">${acts.join('')}</div>` : ''}</article>`;
    }
  });
  async function drawQuiz(cid, qid, still) {
    body().innerHTML = '<p class="hint">Reading the quiz from Canvas…</p>';
    let q;
    try { q = await api(`/desk/c/${cid}/quiz/${qid}`); } catch (err) { if (still()) broke(err, () => drawQuiz(cid, qid, still)); return; }
    if (!still()) return;
    areaHead(q.name, 'Lowest first. Essay and upload questions aren’t here; they have no key to check.');
    courseCrumbs(cid, [{ label: 'Gradebook check', href: `#/c/${cid}/check` }, { label: q.name }]);
    const all = q.questions || [];
    body().innerHTML = all.length ? `<p class="dkLead">${q.flagged ? plural(q.flagged, 'question') + ' to look at.' : 'No question stands out.'}</p>${all.map(x => `
      <article class="dkFind${x.note ? ' flag' : ''}"><h3>Question ${esc(x.n)}: ${x.rate}% got it</h3><p>${esc(x.text)}</p>${x.note ? `<p class="dkWarn">${esc(x.note)}</p>` : ''}
      <ul class="dkAnswers">${x.answers.map(a => `<li class="${a.right ? 'right' : ''}"><span class="num">${a.n}</span> ${esc(a.text)}${a.right ? ' <span class="pill good">key</span>' : ''}</li>`).join('')}</ul></article>`).join('')}`
      : '<p class="dkLead">Nobody has answered it yet.</p>';
  }

  /* ---------------------------------------------------- publisher grades */
  screen('publisher', 'Publisher grades', 'Compare a gradebook file from MyLab, Cengage or another site with Canvas.', null, 'gradebook', (d, cid, rest, again, still) => {
    body().innerHTML = `<section class="dkCard"><h2>Bring in their gradebook</h2>
        <p>Export the gradebook from the publisher’s site as a CSV file. If it only gives you Excel, open it, copy the whole table and paste it here. It stays on this computer.</p>
        <div class="row"><input type="file" id="puFile" accept=".csv,.tsv,.txt" aria-label="Gradebook file"></div>
        ${field('puText', 'Or paste the table', '<textarea id="puText" rows="5" class="dkMono" spellcheck="false"></textarea>')}
        <p class="dkBad" id="puBad" role="alert"></p><div class="row"><button class="btn primary" type="button" id="puGo">Compare with Canvas</button></div></section><div id="puOut"></div>`;
    const text = $('#puText'), out = $('#puOut');
    const compare = async (columns, percent) => {
      $('#puBad').textContent = '';
      let c;
      try { c = await post(`/desk/c/${cid}/publisher`, { text: text.value, columns, percent }); }
      catch (err) { if (still()) $('#puBad').textContent = err.message; return; }
      if (still()) drawCompare(c);
    };
    $('#puGo').onclick = () => compare();
    $('#puFile').onchange = async ev => {
      const f = ev.target.files[0];
      if (!f) return;
      if (/\.xlsx?$/i.test(f.name)) { $('#puBad').textContent = 'That’s an Excel file. Open it, select everything, copy, and paste it in the box.'; return; }
      const raw = new Uint8Array(await f.arrayBuffer());
      const wide = raw[0] === 0xff && raw[1] === 0xfe ? 'utf-16le' : raw[0] === 0xfe && raw[1] === 0xff ? 'utf-16be' : 'utf-8';
      text.value = new TextDecoder(wide).decode(raw);
      compare();
    };
    function drawCompare(c) {
      const picked = Object.fromEntries(c.columns.map(x => [x.column, x.assignment_id]));
      const cols = [...c.columns, ...c.unused].sort((a, b) => a.column - b.column);
      const up = c.rows.filter(r => !r.lower && !r.over);
      out.innerHTML = `<p class="dkLead">${c.rows.length ? `${plural(c.rows.length, 'score')} don’t match` : 'Every score matches'}. ${c.same} already the same, ${plural(c.matched, 'student')} matched.</p>
        ${c.lost.length ? `<p class="dkWarn">Not found in this class: ${esc(c.lost.slice(0, 12).join(', '))}${c.lost.length > 12 ? ` and ${c.lost.length - 12} more` : ''}.</p>` : ''}
        <details class="dkOff"${c.columns.length ? '' : ' open'}><summary>Which column is which (${c.columns.length} matched)</summary><ul class="dkMatch">${cols.map(x => `<li><label for="pc${x.column}">${esc(x.header)}</label>
          <select id="pc${x.column}" data-col="${x.column}">${options(c.assignments.map(a => [a.id, a.name]), picked[x.column] || '', 'Leave out')}</select>
          ${x.assignment_id ? `<label class="dkCheck"><input type="checkbox" data-pct="${x.column}"${x.percent ? ' checked' : ''}> scores are percents</label>` : ''}</li>`).join('')}</ul>
          <button class="btn" type="button" id="puAgain">Compare again</button></details>
        ${c.rows.length ? `<div class="dkScroll"><table class="dkTable"><thead><tr><th><input type="checkbox" id="puAll" aria-label="Tick every higher score" ${up.length ? 'checked' : ''}></th><th>Student</th><th>Assignment</th><th class="num">Canvas</th><th class="num">Publisher</th><th></th></tr></thead><tbody>${
          c.rows.map((r, i) => `<tr><td><input type="checkbox" class="puPick" data-i="${i}" aria-label="Copy ${esc(r.name)}, ${esc(r.assignment)}"${r.lower || r.over ? '' : ' checked'}></td><td>${esc(r.name)}</td><td>${esc(r.assignment)}</td>
            <td class="num">${r.canvas == null ? 'blank' : esc(num(r.canvas))}</td><td class="num">${esc(num(r.publisher))} of ${esc(num(r.points))}</td>
            <td>${r.lower ? '<span class="pill warn">would go down</span>' : r.over ? '<span class="pill warn">over full points</span>' : ''}</td></tr>`).join('')}</tbody></table></div>
          <p class="hint">Scores that would go down, or are over full points, start unticked. Zeros there with a blank here aren’t listed; that’s usually work not done yet.</p>
          <div class="row"><button class="btn primary" type="button" id="puApply">Copy the ticked scores to Canvas…</button></div>` : ''}`;
      $('#puAgain').onclick = () => {
        const columns = {}, percent = {};
        out.querySelectorAll('[data-col]').forEach(s => { if (s.value) columns[s.dataset.col] = s.value; });
        out.querySelectorAll('[data-pct]').forEach(b => { if (columns[b.dataset.pct] === picked[b.dataset.pct]) percent[b.dataset.pct] = b.checked; });
        compare(columns, percent);
      };
      const boxes = [...out.querySelectorAll('.puPick')];
      if ($('#puAll')) $('#puAll').onchange = ev => boxes.forEach(b => { const r = c.rows[+b.dataset.i]; b.checked = ev.target.checked && !r.lower && !r.over; });
      if ($('#puApply')) $('#puApply').onclick = () => {
        const rows = boxes.filter(b => b.checked).map(b => c.rows[+b.dataset.i]).map(r => ({ assignment_id: r.assignment_id, user_id: r.user_id, score: r.publisher, canvas: r.canvas }));
        if (!rows.length) { setStatus('tick at least one score', 'err'); return; }
        runJobConfirmed('Copying scores to Canvas', token => api(`/desk/c/${cid}/publisher/apply`, { body: { rows, confirm: token || undefined } }), got => {
          setStatus(got.message, (got.skipped || []).length ? 'err' : 'ok');
          if ((got.skipped || []).length) openModal(`<h3>${esc(got.message)}</h3><ul class="dkPlain">${got.skipped.map(s => `<li>${esc(s.name)}: ${esc(s.error)}</li>`).join('')}</ul><div class="foot"><span class="spacer"></span><button class="btn primary" id="puClose" type="button">Close</button></div>`, { cls: 'narrow' }).querySelector('#puClose').onclick = closeModal;
          compare(); if (window.shell) window.shell.refresh();
        }, { verb: 'Copy them', title: 'Change these scores in Canvas?', autoClose: true });
      };
    }
  });

  /* -------------------------------------------------------- final grades */
  screen('finals', 'Final grades', 'The letters to file, and the ones that would surprise a student.',
    cid => file(`c/${cid}/finals.csv`, 'Save as a spreadsheet'), 'finals', (d, cid, rest, again) => {
      const rows = d.rows || [];
      const early = d.end && (new Date(d.end) - Date.now()) / 864e5 > 14;
      const letters = [...new Set(['A', 'B', 'C', 'D', 'F', ...rows.map(r => r.final_letter), ...rows.map(r => r.filed)])].filter(Boolean);
      const extra = ['W', 'I', 'AU'].filter(x => !letters.includes(x));
      body().innerHTML = `${early ? `<p class="dkWarn">This class runs until ${esc(day(d.end))}. “Files as” is Canvas’s final grade, and that counts everything not scored yet as a zero. It will look low until the end.</p>` : ''}
        <p class="dkLead">${d.moved ? `${plural(d.moved, 'grade')} changed in Canvas after you filed. ` : ''}${d.filed ? `${d.filed} of ${rows.length} filed.` : 'Nothing written down as filed yet.'}</p>
        <p class="hint">Students see the first letter in Canvas. The second counts blanks as zeros. Where they differ, find out which one is right before you file. This page keeps a note of what you filed; it doesn’t change Canvas or the college’s system.</p>
        <div class="dkTools"><div class="chips" role="group" aria-label="Show"><button class="chip" type="button" data-f="all" aria-pressed="true">Everyone ${rows.length}</button><button class="chip" type="button" data-f="flag" aria-pressed="false">Look first ${d.flagged || 0}</button>${d.moved ? `<button class="chip" type="button" data-f="moved" aria-pressed="false">Changed since filing ${d.moved}</button>` : ''}</div></div>
        <form id="fiForm"><div class="dkScroll"><table class="dkTable"><thead><tr><th>Student</th><th class="num">Student sees</th><th class="num">Files as</th><th>Look at</th><th>Last work</th><th>Filed</th></tr></thead><tbody>${rows.map(r => `<tr data-flag="${r.flags.length ? 1 : 0}" data-moved="${r.moved ? 1 : 0}">
          <td>${student(r.user_id, r.sortable || r.name)}<small>${esc(r.section || '')}</small></td>
          <td class="num"><b>${esc(r.current_letter || '–')}</b> ${r.current == null ? '' : num(r.current)}</td><td class="num"><b class="${r.current_letter !== r.final_letter ? 'dkDiff' : ''}">${esc(r.final_letter || '–')}</b> ${r.final == null ? '' : num(r.final)}</td>
          <td>${r.flags.map(f => `<span class="dkFlag">${esc(f)}</span>`).join('')}</td><td>${esc(day(r.last_work))}</td>
          <td><select data-u="${esc(r.user_id)}" aria-label="Letter filed for ${esc(r.name)}">${options([...letters, ...extra].map(l => [l, l]), r.filed, 'Not filed')}</select></td></tr>`).join('')}</tbody></table></div>
          <div class="dkBar"><button class="btn" type="button" id="fiFill">Fill the empty ones with “Files as”</button><button class="btn primary">Save what I filed</button><span class="hint">Only on your computers, never in Canvas.</span></div></form>`;
      body().querySelectorAll('[data-f]').forEach(b => { b.onclick = () => {
        body().querySelectorAll('[data-f]').forEach(x => x.setAttribute('aria-pressed', String(x === b)));
        body().querySelectorAll('tbody tr').forEach(tr => { tr.hidden = (b.dataset.f === 'flag' && tr.dataset.flag !== '1') || (b.dataset.f === 'moved' && tr.dataset.moved !== '1'); });
      }; });
      const picks = [...body().querySelectorAll('[data-u]')];
      const was = Object.fromEntries(rows.map(r => [r.user_id, r.filed || '']));
      const changed = () => picks.filter(s => s.value !== was[s.dataset.u]);
      guardUnsaved(() => !!(picks[0] && picks[0].isConnected) && changed().length > 0);
      $('#fiFill').onclick = () => { rows.forEach((r, i) => { if (!picks[i].value && r.final_letter) picks[i].value = r.final_letter; }); setStatus('filled in; press Save to keep them', 'ok'); };
      $('#fiForm').onsubmit = async ev => {
        ev.preventDefault();
        const set = changed();
        if (!set.length) { setStatus('nothing to save', 'ok'); return; }
        try { await post(`/desk/c/${cid}/finals`, { letters: Object.fromEntries(set.map(s => [s.dataset.u, s.value])) }); setStatus('saved', 'ok'); again(); } catch (err) { said(err); }
      };
    });

  /* ------------------------------------------------------- roster report */
  screen('classlist', 'Roster report', 'Who never showed up, and each student’s last day of real work.',
    cid => file(`c/${cid}/roster.csv`, 'Save as a spreadsheet'), 'roster', (d, cid, rest, again) => {
      const rows = d.rows || [], none = rows.filter(r => r.no_show);
      body().innerHTML = `<p class="dkLead">${none.length ? `${plural(none.length, 'student')} ${none.length === 1 ? 'has' : 'have'} never taken part: ${esc(none.map(r => r.name).join(', '))}.` : 'Everyone on the roster has taken part.'}</p>
        <p class="hint">Taking part means turning work in, or being marked here in Attendance. Opening Canvas doesn’t count, because it doesn’t for financial aid either.${d.report_by ? ` No-shows are due ${esc(day(d.report_by))}.` : ''}</p>
        <div class="dkScroll"><table class="dkTable"><thead><tr><th>Student</th><th>Standing</th><th>Last took part</th><th>Last opened Canvas</th><th class="num">Things turned in</th></tr></thead><tbody>${rows.map(r => `<tr>
          <td>${student(r.user_id, r.sortable || r.name)}<small>${esc(r.section || '')}</small></td><td>${r.no_show ? '<span class="pill warn">no-show</span>' : esc(cap(r.state))}</td><td>${esc(day(r.last_took_part) || 'never')}</td>
          <td>${esc(day(r.last_opened) || 'never')}</td><td class="num">${esc(r.count)}</td></tr>`).join('')}</tbody></table></div>
        <section class="dkCard"><h2>Sign it</h2><p>Keeps a dated note that you checked this roster, with the no-shows on it. It isn’t sent anywhere; the college’s own form still has to be filed.</p>
          <div class="row">${field('roNote', 'Note', '<input id="roNote" type="text" maxlength="300" placeholder="Optional">')}<button class="btn primary" type="button" id="roSign">Sign this roster</button></div>
          ${(d.signed || []).length ? `<ul class="dkPlain">${d.signed.map(s => `<li>${esc(day(s.at))}: signed by ${esc(s.name)}, ${plural(s.students, 'student')}, ${s.no_shows.length ? 'no-shows ' + esc(s.no_shows.join(', ')) : 'no no-shows'}${s.note ? '. ' + esc(s.note) : ''}</li>`).join('')}</ul>` : ''}</section>`;
      $('#roSign').onclick = () => post(`/desk/c/${cid}/roster/sign`, { note: $('#roNote').value }).then(() => { setStatus('signed', 'ok'); again(); }, said);
    });

  /* ----------------------------------------------------- contact by week */
  screen('contact', 'Contact by week', 'What an online-course review asks for: regular contact that you started.',
    cid => file(`c/${cid}/evidence.csv`, 'Save as a spreadsheet'), 'evidence', (d, cid) => {
      const weeks = d.weeks || [];
      body().innerHTML = `<p class="dkLead">${!weeks.length ? 'The class hasn’t started.' : d.gaps ? `${plural(d.gaps, 'week')} with little or nothing on record.` : 'Something on record every week.'}
          ${d.turnaround != null ? ` Grades come back in about ${plural(d.turnaround, 'day')}.` : ''}</p>
        ${weeks.length ? `<div class="dkScroll"><table class="dkTable"><thead><tr><th>Week</th>${d.kinds.map(k => `<th class="num">${esc(k[1])}</th>`).join('')}<th></th></tr></thead><tbody>${weeks.map(w => `<tr class="${w.gap ? 'gap' : ''}">
          <th scope="row">${w.n}<small>${esc(w.label)}</small></th>${d.kinds.map(k => `<td class="num">${w.cells[k[0]] || '<span class="dkNil">0</span>'}</td>`).join('')}<td>${w.now ? 'this week' : w.gap ? '<span class="pill warn">thin</span>' : ''}</td></tr>`).join('')}</tbody></table></div>` : ''}
        <p class="hint">Federal rules for distance courses ask for regular, substantive contact: teaching, feedback on work, answering questions, talking about the content. A score with no comment doesn’t count for much. Phone calls and office visits only show if you <a href="#/reach/log">write them down</a>.</p>
        <div class="row"><a class="btn" href="#/announce/${esc(cid)}">Write to the class</a></div>`;
    });

  /* ------------------------------------------------------------ outcomes */
  screen('outcomes', 'Outcomes', 'Tie each outcome to the work that shows it, and the count is done for you.',
    cid => file(`c/${cid}/outcomes.csv`, 'Save as a spreadsheet', 'Totals only. No student is named.'), 'outcomes', (d, cid, rest, again) => {
      const rows = d.rows || [];
      body().innerHTML = `${rows.length ? `<div class="dkScroll"><table class="dkTable"><thead><tr><th>Outcome</th><th>Shown by</th><th class="num">Assessed</th><th class="num">Met it</th><th class="num">Average</th><th><span class="srOnly">Actions</span></th></tr></thead><tbody>${rows.map((r, i) => `<tr>
          <td>${r.code ? `<b>${esc(r.code)}</b> ` : ''}${esc(r.text)}</td><td>${r.work.length ? esc(r.work.map(w => w.name).join(', ')) : '<span class="pill warn">no work picked</span>'}</td>
          <td class="num">${r.assessed}</td><td class="num">${r.percent == null ? '–' : `<b>${num(r.percent)}%</b><small>${r.met} at ${r.benchmark}% or better</small>`}</td><td class="num">${r.average == null ? '–' : num(r.average) + '%'}</td>
          <td><button class="btn sm" type="button" data-o="${i}" aria-label="Change ${esc(r.code || r.text)}">Pick the work…</button></td></tr>`).join('')}</tbody></table></div>` : ''}
        <section class="dkCard"><h2>${rows.length ? 'Add more' : 'Paste the outcomes from your syllabus'}</h2>${field('ouPaste', 'One on each line. A code in front is fine: “GELO 2. Think critically about…”', '<textarea id="ouPaste" rows="6"></textarea>')}
          <p class="dkBad" id="ouBad" role="alert"></p><div class="row"><button class="btn primary" type="button" id="ouAdd">Add them</button></div></section>
        <p class="hint">A student meets an outcome when their points across its work reach the benchmark. Excused and unscored work is left out. The spreadsheet has totals only, with no student named.</p>`;
      $('#ouAdd').onclick = () => post(`/desk/c/${cid}/outcomes`, { paste: $('#ouPaste').value }).then(again, err => { $('#ouBad').textContent = err.message; });
      body().querySelectorAll('[data-o]').forEach(b => { b.onclick = () => {
        const r = rows[+b.dataset.o], has = new Set(r.work.map(w => w.id));
        const m = openModal(`<h3>${esc(r.code || 'This outcome')}</h3><form id="owForm" class="dkForm">${field('owText', 'Outcome', `<textarea id="owText" rows="3">${esc(r.text)}</textarea>`)}
          <div class="dkPair">${field('owCode', 'Code', `<input id="owCode" type="text" maxlength="40" value="${esc(r.code)}">`)}${field('owBar', 'Met at, in percent', `<input id="owBar" type="number" min="1" max="100" value="${esc(r.benchmark)}">`)}</div>
          <fieldset class="dkPick"><legend>Work that shows it</legend>${d.work.map(w => `<label><input type="checkbox" value="${esc(w.id)}"${has.has(w.id) ? ' checked' : ''}> ${esc(w.name)}</label>`).join('')}</fieldset>
          <p class="dkBad" id="owBad" role="alert"></p><div class="foot"><button class="btn danger" type="button" id="owDrop">Delete</button><span class="spacer"></span><button class="btn" type="button" id="owCancel">Cancel</button><button class="btn primary">Save</button></div></form>`, { cls: 'narrow' });
        const save = data => post(`/desk/c/${cid}/outcomes`, { id: r.id, ...data }).then(() => { closeModal(); again(); }, err => { m.querySelector('#owBad').textContent = err.message; });
        m.querySelector('#owCancel').onclick = closeModal;
        m.querySelector('#owDrop').onclick = () => save({ remove: true });
        m.querySelector('#owForm').onsubmit = ev => { ev.preventDefault(); save({ text: m.querySelector('#owText').value, code: m.querySelector('#owCode').value, benchmark: +m.querySelector('#owBar').value || 0,
          assignments: [...m.querySelectorAll('.dkPick input:checked')].map(x => x.value) }); };
      }; });
    });

  /* ------------------------------------------------------- ready to open */
  registerArea({ id: 'ready', label: 'Ready to open?', zone: 'desk', open: async cid => {
    const still = open('Ready to open?', 'What a course copy leaves behind, found before a student does.', '<button class="btn primary" id="reGo" type="button">Check the course</button>');
    areaTabs([]);
    courseCrumbs(cid, [{ label: 'Ready to open?' }]);
    const draw = d => {
      if (!d || !d.checks) { body().replaceChildren(emptyState('Reads the syllabus, pages, assignments, quizzes and modules, and lists what would trip a student on day one: last term’s name, dates outside the term, empty quizzes, access codes, weights that don’t add up. It only reads.', 'Check the course', go)); return; }
      const fix = { bad: 'Fix before it opens', warn: 'Worth a look', ok: 'Fine' };
      body().innerHTML = `<p class="dkLead">${d.count.bad ? `${plural(d.count.bad, 'thing')} to fix, ${d.count.warn} to look at.` : d.count.warn ? `Nothing broken. ${plural(d.count.warn, 'thing')} worth a look.` : 'Ready.'} <span class="hint">Checked ${esc(ago(d.at))}</span></p>
        ${Object.entries(fix).map(([lv, name]) => { const rows = d.checks.filter(c => c.level === lv); return rows.length ? `<section class="dkGroup ${lv === 'bad' ? 'now' : ''}"><h2>${name}</h2>${lv === 'ok'
          ? `<ul class="dkPlain">${rows.map(c => `<li>${esc(c.title)}</li>`).join('')}</ul>`
          : rows.map(c => `<article class="dkFind"><h3>${esc(c.title)}</h3>${c.detail ? `<p>${esc(c.detail)}</p>` : ''}${c.items.length ? `<ul class="dkPlain">${c.items.map(i => `<li>${esc(i)}</li>`).join('')}${c.more ? `<li>and ${c.more} more</li>` : ''}</ul>` : ''}
            <div class="row"><a class="btn sm" href="${esc(c.url)}" target="_blank" rel="noopener">Open in Canvas</a>${c.fix === 'dates' ? `<a class="btn sm" href="#/c/${esc(cid)}/tools/dates">Shift the dates</a>` : ''}</div></article>`).join('')}</section>` : ''; }).join('')}`;
    };
    function go() { runJob('Checking the course', () => post(`/desk/c/${cid}/ready`), got => { if (still()) draw(got); }, { autoClose: true }); }
    $('#reGo').onclick = go;
    try { const last = await api(`/desk/c/${cid}/ready`); if (still()) draw(last); } catch (err) { if (still()) broke(err, go); }
  } });

  /* On a student's page: what was said to them, what they were given, and the
     two things most often done next. */
  window.deskStudent = async (uid, host) => {
    let r, x;
    try { [r, x] = await Promise.all([api('/desk/reach'), api('/desk/exceptions')]); } catch (_) { return; }
    if (!host || !host.isConnected || !(r.people || []).some(p => p.user_id === uid)) return;
    const talks = (r.contacts || []).filter(c => c.user_id === uid), ext = (x.rows || []).filter(e => e.user_id === uid);
    const why = (r.rows || []).filter(p => p.user_id === uid);
    host.innerHTML = `<h3>In touch</h3>${why.map(p => `<p class="dkWarn">${esc(p.course)}: ${esc(p.reasons.join('; '))}. <a href="#/reach">Write to them</a></p>`).join('')}
      ${talks.length ? `<ul class="dkPlain">${talks.slice(0, 8).map(c => `<li><b>${esc(day(c.at))}</b>, ${esc(c.how)}, ${esc(c.course)}: ${esc(c.about)}${c.outcome ? ` <span class="muted">${esc(c.outcome)}</span>` : ''}</li>`).join('')}</ul>` : '<p class="muted">Nothing written down yet.</p>'}
      <h3>Extensions given</h3>${ext.length ? `<ul class="dkPlain">${ext.slice(0, 8).map(e => `<li><b>${esc(day(e.at))}</b>, ${esc(e.course)}: ${esc(e.assignment)}, until ${esc(day(e.now))}${e.kind ? ` <span class="muted">${esc(e.kind)}</span>` : ''}</li>`).join('')}</ul>` : '<p class="muted">None this term.</p>'}
      <p><button class="btn" type="button" id="stTalk">Write down a contact…</button> <a class="btn" href="#/extend/${esc(uid)}">Give an extension…</a></p>`;
    host.querySelector('#stTalk').onclick = () => {
      const first = r.people.find(p => p.user_id === uid);
      window.desk.noteContact(r, { user_id: uid, course_id: first.course_id }, () => window.deskStudent(uid, host));
    };
  };

  /* The course page opens with what is waiting in that course. */
  window.deskHub = async (cid, host) => {
    let d = window.shell && window.shell.data();
    if (!d) { try { d = await api('/desk/today'); } catch (_) { return; } }
    if (!host.isConnected) return;
    const rows = (d.items || []).filter(i => String(i.course_id) === String(cid));
    if (!rows.length) return;
    host.innerHTML = `<div class="sectionHead"><h2>Waiting in this class</h2></div><ul class="dkList">${rows.slice(0, 6).map(window.desk.rowHtml).join('')}</ul>${rows.length > 6 ? `<p class="hint">And ${rows.length - 6} more on <a href="#/">Today</a>.</p>` : ''}`;
    window.desk.wireRows(host, async () => { if (window.shell) await window.shell.refresh(); host.innerHTML = ''; window.deskHub(cid, host); });
  };
})();
