/* CourseForge Studio - the frame around every screen: the list down the left
   side, the Ctrl+K box, and the practice-college notice.

   The left side answers two questions wherever you stand: what is there to do,
   and where does the thing I want live. The first group is about the whole
   job. The second is one course at a time, opened in place. */
(function () {
  'use strict';

  const ICONS = {
    today: 'M4 6h16v14H4zM4 10h16M8 3v4M16 3v4M8.5 15l2.2 2.2L15.5 13',
    inbox: 'M4 6h16v12H4zM4 7l8 6 8-6',
    schedule: 'M5 5h14v15H5zM5 9h14M9 3v4M15 3v4M8 13h3M13 13h3M8 16.5h3',
    reach: 'M12 20s-7-4.4-7-9.6A3.9 3.9 0 0 1 12 8a3.9 3.9 0 0 1 7 2.4C19 15.6 12 20 12 20z',
    students: 'M9 11a3.2 3.2 0 1 0 0-6.4A3.2 3.2 0 0 0 9 11zM3.5 19c.4-3.4 2.6-5 5.5-5s5.1 1.6 5.5 5M16 11a2.6 2.6 0 1 0-1.4-4.8M16.5 14c2.3.2 3.7 1.7 4 4.4',
    paperwork: 'M6 3.5h8l4 4V20.5H6zM14 3.5v4h4M9 12h6M9 15.5h6',
    extend: 'M12 20a8 8 0 1 0 0-16 8 8 0 0 0 0 16zM12 8v4.4l3 1.8',
    announce: 'M4 10v4h3l7 4V6l-7 4zM17.5 9.2a4 4 0 0 1 0 5.6',
    courses: 'M4 5.5h7v13H4zM13 5.5h7v13h-7z',
    more: 'M5 7h14M5 12h14M5 17h14',
    settings: 'M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM12 3v3M12 18v3M3 12h3M18 12h3M5.6 5.6l2.2 2.2M16.2 16.2l2.2 2.2M18.4 5.6l-2.2 2.2M7.8 16.2l-2.2 2.2',
    search: 'M11 17.5a6.5 6.5 0 1 0 0-13 6.5 6.5 0 0 0 0 13zM16 16l4.5 4.5',
    fold: 'M4 5h16v14H4zM9.5 5v14',
  };
  const icon = name => `<svg class="ico" viewBox="0 0 24 24" width="18" height="18" fill="none"
    stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"
    aria-hidden="true"><path d="${ICONS[name] || ICONS.more}"/></svg>`;

  const MAIN = [
    { id: 'today', label: 'Today', href: '#/' },
    { id: 'inbox', label: 'Inbox', href: '#/inbox' },
    { id: 'schedule', label: 'Term schedule', href: '#/schedule' },
    { id: 'students', label: 'Students', href: '#/students', also: ['student'] },
    { id: 'reach', label: 'Reach out', href: '#/reach' },
    { id: 'extend', label: 'Extensions', href: '#/extend', also: ['extensions'] },
    { id: 'announce', label: 'Announce', href: '#/announce' },
    { id: 'paperwork', label: 'Paperwork', href: '#/paperwork' },
  ];
  /* The parts of one course, in the order a term uses them. */
  const COURSE = [
    ['Grades', [
      { id: 'grade', label: 'Assignments', also: ['a'] },
      { id: 'check', label: 'Gradebook check' },
      { id: 'publisher', label: 'Publisher grades' },
      { id: 'finals', label: 'Final grades' },
    ]],
    ['Class', [
      { id: 'attendance', label: 'Attendance' },
      { id: 'classlist', label: 'Roster report' },
      { id: 'contact', label: 'Contact by week' },
      { id: 'outcomes', label: 'Outcomes' },
    ]],
    ['Course', [
      { id: 'ready', label: 'Ready to open?' },
      { id: 'build', label: 'Build' },
      { id: 'a11y', label: 'Accessibility' },
      { id: 'tools', label: 'Tools' },
      { id: 'assistant', label: 'Assistant' },
      { id: 'record', label: 'Record' },
    ]],
  ];
  const MORE = [
    { id: 'reports', label: 'Reports', href: '#/reports' },
    { id: 'roster', label: 'Accommodations', href: '#/roster' },
    { id: 'batch', label: 'Restyle courses', href: '#/batch' },
    { id: 'files', label: 'File compliance', href: '#/files' },
    { id: 'settings', label: 'Settings', href: '#/settings' },
  ];

  const mem = { data: null, unread: null, timer: null };
  const FOLD_KEY = 'cf.sideFolded';
  const folded = () => { try { return localStorage.getItem(FOLD_KEY) === '1'; } catch (_) { return false; } };

  const count = (n, words) => (n ? `<span class="n" title="${esc(n + ' ' + words)}">${esc(n)}<span class="srOnly"> ${esc(words)}</span></span>` : '');

  function link(it, on, extra) {
    return `<a class="sideLink" href="${esc(it.href)}" title="${esc(it.label)}"${on ? ' aria-current="page"' : ''}>
      ${icon(it.icon || it.id)}<span class="t">${esc(it.label)}</span>${extra || ''}</a>`;
  }

  /* ---------------------------------------------------------------- draw */
  function paint() {
    const side = $('#side');
    if (!side) return;
    const r = S.route || parseRoute();
    const top = r.parts[0] || 'today';
    const inCourse = r.courseId ? String(r.courseId) : '';
    const data = mem.data || {};
    const nums = { today: (data.items || []).filter(i => i.when !== 'week').length, inbox: mem.unread,
      paperwork: (data.items || []).filter(i => i.kind === 'duty' && i.when === 'now').length };
    const words = { today: 'for today', inbox: 'unread', paperwork: 'due or overdue' };
    const courses = (data.courses || []).map(c => ({ ...c, id: String(c.id) }));
    if (inCourse && !courses.some(c => c.id === inCourse)) {
      const known = [S.course, ...(S.courses || [])].find(c => c && String(c.id) === inCourse);
      courses.push({ id: inCourse, title: known ? courseTitle(known) : 'This course' });
    }
    const scroll = side.querySelector('.sideScroll');
    const at = scroll ? scroll.scrollTop : 0;
    const focus = side.contains(document.activeElement) ? document.activeElement.getAttribute('href') : null;
    const isMore = MORE.some(m => m.id === top);
    side.innerHTML = `
      <div class="sideTop">
        <a href="#/" class="brandHome" aria-label="CourseForge Studio home"><span class="mark" aria-hidden="true">CF</span>
          <span class="t">CourseForge Studio</span></a>
        <button type="button" class="sideFold" id="sideFold" title="Fold or open this menu"
          aria-label="Fold or open the menu" aria-expanded="${!document.body.classList.contains('sideSlim')}">${icon('fold')}</button>
      </div>
      <button type="button" class="sideFind" id="sideFind" title="Find a student, a course, an assignment or a screen (Ctrl+K)">
        ${icon('search')}<span class="t">Find anything</span><kbd>Ctrl K</kbd></button>
      <div class="sideScroll">
        <ul>${MAIN.map(m => `<li>${link(m, top === m.id || (m.also || []).includes(top),
          count(nums[m.id], words[m.id]))}</li>`).join('')}</ul>
        <h2 class="sideH"><a href="#/courses"${top === 'courses' ? ' aria-current="page"' : ''}>Courses</a></h2>
        <a class="sideLink slimOnly" href="#/courses" title="Courses">${icon('courses')}<span class="t">Courses</span></a>
        <ul class="sideCourses">${courses.map(c => courseHtml(c, inCourse, r)).join('')
          || '<li class="sideNone">Your courses show here once Canvas has been read.</li>'}
          <li><a class="sideLink plain" href="#/courses"><span class="t">All courses</span></a></li></ul>
        <details class="sideMore"${isMore || mem.moreOpen ? ' open' : ''}><summary>More</summary>
          <ul>${MORE.map(m => `<li><a class="sideLink plain" href="${m.href}"${top === m.id ? ' aria-current="page"' : ''}>
            <span class="t">${esc(m.label)}</span></a></li>`).join('')}</ul></details>
      </div>`;
    side.querySelector('#sideFold').onclick = fold;
    side.querySelector('#sideFind').onclick = () => find();
    side.querySelector('.sideMore').ontoggle = ev => { mem.moreOpen = ev.target.open; };
    side.querySelector('.sideScroll').scrollTop = at;
    if (focus) { const again = [...side.querySelectorAll('a')].find(a => a.getAttribute('href') === focus); if (again) again.focus(); }
    const here = side.querySelector('.sideCourses [aria-current="page"]');
    if (here && here.scrollIntoView) here.scrollIntoView({ block: 'nearest' });
  }

  function courseHtml(c, open, r) {
    const on = c.id === open;
    const todo = (+c.to_grade || 0) + (+c.waiting || 0);
    const part = r.areaId || '';
    return `<li class="${on ? 'open' : ''}"><a class="sideLink course" href="#/c/${esc(c.id)}"
        title="${esc(c.title)}"${on && !part ? ' aria-current="page"' : ''}><span class="t">${esc(c.title)}</span>
        ${count(todo, 'to grade or answer')}</a>${on ? COURSE.map(([name, rows]) => `
        <div class="sideSub" role="group" aria-label="${esc(name)}"><span class="sideCap">${esc(name)}</span>
          <ul>${rows.map(x => `<li><a class="sideLink sub" href="#/c/${esc(c.id)}/${x.id}"${
            part === x.id || (x.also || []).includes(part) ? ' aria-current="page"' : ''}>
            <span class="t">${esc(x.label)}</span></a></li>`).join('')}</ul></div>`).join('') : ''}</li>`;
  }

  /* On a small window the list is a drawer; on a wide one, a strip of icons. */
  function fold() {
    if (document.body.classList.contains('sideOut')) return drawer(false);
    if (innerWidth <= 900) return drawer(true);
    const slim = !document.body.classList.contains('sideSlim');
    document.body.classList.toggle('sideSlim', slim);
    if (S.view !== 'work') { try { localStorage.setItem(FOLD_KEY, slim ? '1' : '0'); } catch (_) { /* private mode */ } }
    paint();
    $('#sideFold').focus();
  }
  function drawer(out) {
    document.body.classList.toggle('sideOut', out);
    const b = $('#sideOpen');
    if (b) b.setAttribute('aria-expanded', String(out));
    if (out) { const first = $('#side a'); if (first) first.focus(); } else if (b && innerWidth <= 900) b.focus();
  }

  /* ---------------------------------------------------------------- data */
  /* The day's list is read from disk, so asking for it costs nothing. */
  async function refresh() {
    try { mem.data = await api('/desk/today'); } catch (_) { return null; }
    paint();
    notice();
    return mem.data;
  }
  function notice() {
    const host = $('#practice');
    if (!host || !mem.data) return;
    host.hidden = !mem.data.practice;
    if (mem.data.practice && !host.innerHTML) {
      host.innerHTML = '<b>Practice college.</b> <span>Everyone here is made up and nothing reaches Canvas. Try anything.</span>';
    }
  }

  /* ---------------------------------------------------------------- find */
  const SCREENS = [...MAIN, { id: 'courses', label: 'Courses', href: '#/courses' }, ...MORE,
    { label: 'A longer absence: move several due dates', href: '#/extensions' },
    { label: 'Saved answers', href: '#/announce/answers' },
    { label: 'Save every gradebook', href: '#/settings/copies' }]
    .map(s => ({ kind: 'screen', label: s.label, hint: '', href: s.href }));
  const KIND = { screen: 'Go to', course: 'Course', student: 'Student', assignment: 'Assignment', part: 'In this course' };

  function score(row, words) {
    const text = (row.label + ' ' + row.hint).toLowerCase(), name = row.label.toLowerCase();
    let got = 0;
    for (const w of words) {
      if (!text.includes(w)) return -1;
      got += name.startsWith(w) ? 6 : name.split(/[\s:,-]+/).some(p => p.startsWith(w)) ? 4 : name.includes(w) ? 2 : 1;
    }
    return got + ({ screen: 1.5, part: 1.4, course: 1.2, student: 1, assignment: 0 })[row.kind];
  }

  async function find() {
    if ($('#modalHost').innerHTML && !$('#findBox')) return;       // a question is waiting for an answer
    const dialog = openModal(`<label class="srOnly" for="findBox">Find a student, a course, an assignment or a screen</label>
      <input id="findBox" type="text" autocomplete="off" spellcheck="false" autofocus role="combobox" aria-expanded="true"
        aria-controls="findList" aria-autocomplete="list" placeholder="A student, a course, an assignment, a screen…">
      <ul id="findList" role="listbox" aria-label="Matches"></ul>
      <p class="hint findFoot">Arrow keys to move, Enter to open, Esc to close</p>`, { cls: 'findModal', label: 'Find anything' });
    const box = dialog.querySelector('#findBox'), list = dialog.querySelector('#findList');
    const r = S.route || {};
    const parts = r.courseId ? COURSE.flatMap(([, rows]) => rows).map(x => ({ kind: 'part', label: x.label,
      hint: S.course ? courseTitle(S.course) : '', href: `#/c/${r.courseId}/${x.id}` })) : [];
    let rows = [...SCREENS, ...parts], hits = [], at = 0;
    const draw = () => {
      const words = box.value.toLowerCase().split(/\s+/).filter(Boolean);
      hits = words.length ? rows.map(x => [score(x, words), x]).filter(x => x[0] >= 0)
        .sort((a, b) => b[0] - a[0] || a[1].label.localeCompare(b[1].label)).slice(0, 12).map(x => x[1])
        : [...parts, ...SCREENS].slice(0, 12);
      at = Math.min(at, Math.max(0, hits.length - 1));
      list.innerHTML = hits.map((h, i) => `<li role="option" id="find-${i}" aria-selected="${i === at}" data-i="${i}">
        <span class="fk">${esc(KIND[h.kind] || '')}</span><span class="fl">${esc(h.label)}</span>
        <span class="fh">${esc(h.hint || '')}</span></li>`).join('') || '<li class="findNone">Nothing by that name.</li>';
      box.setAttribute('aria-activedescendant', hits.length ? 'find-' + at : '');
      const on = list.querySelector('[aria-selected="true"]');
      if (on) on.scrollIntoView({ block: 'nearest' });
    };
    const go = i => {
      const h = hits[i];
      if (!h) return;
      closeModal();
      if (location.hash === h.href) route(); else location.hash = h.href;
    };
    box.oninput = () => { at = 0; draw(); };
    box.onkeydown = ev => {
      const step = { ArrowDown: 1, ArrowUp: -1 }[ev.key];
      if (step) { ev.preventDefault(); at = (at + step + hits.length) % Math.max(1, hits.length); draw(); }
      if (ev.key === 'Enter') { ev.preventDefault(); go(at); }
    };
    list.onclick = ev => { const li = ev.target.closest('[data-i]'); if (li) go(+li.dataset.i); };
    draw();
    box.focus();
    try { rows = [...SCREENS, ...parts, ...((await api('/desk/jump')).rows || [])]; if (box.isConnected) draw(); }
    catch (_) { /* the screens still work */ }
  }

  document.addEventListener('keydown', ev => {
    if ((ev.ctrlKey || ev.metaKey) && !ev.altKey && !ev.shiftKey && ev.key.toLowerCase() === 'k') {
      ev.preventDefault();
      if ($('#findBox')) closeModal(); else find();
    } else if (ev.key === 'Escape' && document.body.classList.contains('sideOut')) { ev.preventDefault(); drawer(false); }
  });
  document.addEventListener('studio:view', ev => {
    document.body.classList.toggle('sideSlim', ev.detail.view === 'work' || folded());
    document.body.classList.remove('sideOut');
    paint();
    const id = S.route && S.route.courseId;
    if (id) ensureCourse(id).then(() => { if (S.route && S.route.courseId === id) paint(); });
  });
  document.addEventListener('studio:unread', ev => { mem.unread = ev.detail; paint(); });
  document.addEventListener('studio:booted', () => {
    refresh();
    clearInterval(mem.timer);
    mem.timer = setInterval(refresh, 180000);
  });
  document.addEventListener('click', ev => {
    if (ev.target.closest('#sideOpen')) drawer(true);
    else if (ev.target.id === 'sideShade' || ev.target.closest('#side a')) document.body.classList.remove('sideOut');
  });
  document.body.classList.toggle('sideSlim', folded());
  paint();

  window.shell = { refresh, paint, find, data: () => mem.data, adopt: d => { mem.data = d; paint(); notice(); }, icon };
})();
