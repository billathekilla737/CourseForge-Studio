// The screens around grading, in a real browser with a made-up server behind
// them. Run by tests/test_browser_grading.py. No network, no Canvas.
const { chromium } = require('playwright');
const assert = require('assert');
const fs = require('fs');
const path = require('path');

const WEB = path.join(__dirname, '..', '..', 'courseforge', 'web');
const TYPES = { '.html': 'text/html', '.js': 'text/javascript', '.mjs': 'text/javascript',
  '.css': 'text/css', '.svg': 'image/svg+xml' };
const CLOSE = '#modalHost .foot button:visible:text-is("Close")';
const sleep = ms => new Promise(r => setTimeout(r, ms));

/* `answer(method, path, body, job)` is the server. `job(fn)` starts a job whose
   state is whatever `fn()` says each time it is asked. */
async function open(browser, hash, answer, scheme) {
  const page = await browser.newPage({ colorScheme: scheme || 'light',
    viewport: { width: 1400, height: 900 } });
  const sent = [], errors = [], jobs = {};
  const job = fn => {
    const id = 'j' + (Object.keys(jobs).length + 1);
    jobs[id] = fn;
    return { job: id };
  };
  page.on('pageerror', e => errors.push(e.message));
  await page.route('**/*', async r => {
    const url = new URL(r.request().url());
    if (url.pathname.startsWith('/api/')) {
      const at = url.pathname.slice(4), method = r.request().method();
      let body = null;
      try { body = r.request().postDataJSON(); } catch (_) { /* none */ }
      if (method === 'POST') sent.push({ at, body });
      let out;
      if (at.startsWith('/jobs/')) out = (jobs[at.split('/')[2]] || (() => ({ state: 'error', error: '?' })))();
      else out = await answer(method, at, body, job);
      if (out === undefined) {
        out = at === '/health' ? { canvas: { ok: true, name: 'I' }, base_url: 'https://canvas.test',
          claude: { logged_in: true }, pseudonymize: true }
          : at === '/courses' ? [{ id: '1', name: 'Alpha 101' }, { id: '2', name: 'Beta 202' }]
            : at === '/nicknames' ? { by_id: {} } : at === '/claude-check' ? { logged_in: true } : {};
      }
      const status = (out && out.status_code) || 200;
      return r.fulfill({ status, json: out }).catch(() => {});
    }
    const file = path.join(WEB, url.pathname === '/' ? 'index.html' : url.pathname);
    if (!fs.existsSync(file)) return r.fulfill({ status: 404, body: '' });
    return r.fulfill({ body: fs.readFileSync(file),
      contentType: TYPES[path.extname(file)] || 'application/octet-stream' });
  });
  await page.addInitScript(() => sessionStorage.setItem('cg.riskBoot', '1'));
  await page.goto('http://studio.test/' + hash);
  await sleep(900);
  return { page, sent, errors,
    go: async (h, wait = 700) => { await page.evaluate(x => { location.hash = x; }, h); await sleep(wait); },
    posts: re => sent.filter(s => re.test(s.at)),
    text: sel => page.$eval(sel, e => e.innerText).catch(() => '') };
}
const done = result => () => ({ state: 'done', result });

const queue = people => {
  const students = people.map(([id, state]) => ({ user_id: id, name: 'Student ' + id, state, score: 9,
    possible: 10, scores: {}, comment: 'hi', overlap_with: [], flags: [] }));
  const n = s => students.filter(r => r.state === s).length;
  return { counts: { review: n('review'), approved: n('approved'), total: students.length },
    assignments: [{ id: '5', name: 'HW', rubric: [], students }] };
};
const gradeAll = over => (m, at, body, job) => {
  const o = over && over(m, at, body, job);
  if (o) return o;
  if (/plan$/.test(at)) return job(done({ assignments: [{ id: '5', name: 'HW', fresh: 2, notes: '', has_rubric: true }] }));
  if (/read$/.test(at)) return job(done({ summary: 'ok', source: 'claude' }));
  if (/carry$/.test(at)) return job(done({}));
  if (/notes$/.test(at)) return { notes: body.text };
  if (/grade-all$/.test(at)) return queue([['p1', 'review'], ['p2', 'review']]);
  return undefined;
};

const tests = {
  async 'placing a draft sends what was typed'(b) {
    let rec = { id: 'd1', title: 'Week 1', kind: 'page', html: '<p>OLD</p>', publish: true };
    const x = await open(b, '#/c/1/build/draft/d1', (m, at, body, job) => {
      if (/place$/.test(at)) return job(() => ({ state: 'error', needs_confirm: true, confirm: 't', summary: 'Create it' }));
      if (/preview$/.test(at)) return { html: rec.html, style: { ok: true, chips: [], failed: [] } };
      if (/drafts(\/d1)?$/.test(at)) { if (m === 'POST') rec = { ...rec, ...body }; return { draft: rec }; }
      return undefined;
    });
    await x.page.fill('#bdHtml', '<p>MINE</p>');
    await x.page.click('#bdPlace');
    await x.page.waitForSelector('#cfNo');
    assert.equal(rec.html, '<p>MINE</p>');
    return x;
  },
  async 'a finished draft never replaces a typed reply'(b) {
    let ready = false;
    const thread = id => ({ id, subject: 'S' + id, with: [{ user_id: id, name: 'P' + id, tag: 'Student-' + id }],
      transcript: [{ from: 'Student-' + id, body: 'hello' }], unread: false });
    const x = await open(b, '#/inbox/a', (m, at, body, job) => {
      if (/a\/read$/.test(at)) return job(() => ready ? { state: 'done', result: { asking: 'x', draft: 'Dear A' } } : { state: 'running' });
      const one = at.match(/^\/inbox\/([ab])$/);
      if (one) return thread(one[1]);
      if (at === '/inbox') return { threads: [thread('a'), thread('b')], unread: 0 };
      return undefined;
    });
    await x.page.click('#ibManual');
    await x.page.fill('#ibReply', 'my own words');
    await x.page.click('#ibRead');
    await x.page.click('#ibGo');
    await sleep(400);
    await x.page.click(CLOSE);           // "Close keeps it running"
    ready = true;
    await x.page.waitForSelector('#ibOfferedUse');
    assert.equal(await x.page.inputValue('#ibReply'), 'my own words');
    await x.page.click('#ibOfferedUse');
    assert.equal(await x.page.inputValue('#ibReply'), 'Dear A');
    return x;
  },
  async 'a double-click approves one student'(b) {
    let state = [['p1', 'review'], ['p2', 'review']];
    const x = await open(b, '#/c/1/grade/all', gradeAll((m, at, body) => {
      if (/approve$/.test(at)) {
        state = state.map(([id, s]) => [id, body.items[0].user_ids.includes(id) ? 'approved' : s]);
        return { marked: 1, queue: queue(state) };
      }
      return /grade-all$/.test(at) ? queue(state) : null;
    }));
    await x.page.dblclick('[data-uid="p1"] [data-ga-act="approve"]');
    await sleep(900);
    assert.deepEqual(state, [['p1', 'approved'], ['p2', 'review']]);
    await x.page.click('[data-uid="p2"] [data-ga-act="approve"]');
    await sleep(500);
    assert.equal(state[1][1], 'approved', 'the next one still works');
    return x;
  },
  async 'Grade all saves typed notes, starts from an empty queue, and stays put'(b) {
    let over = false;
    const x = await open(b, '#/c/1/grade/all', gradeAll((m, at, body, job) => {
      if (/run$/.test(at)) return job(() => over ? { state: 'done', result: {} } : { state: 'running' });
      if (/student\/9$/.test(at)) return { user_id: '9', name: 'Pat Doe' };
      return /grade-all$/.test(at) ? {} : null;
    }));
    await x.page.click('#gaEmptyStart');
    await x.page.click('#gaPlanGo');
    await x.page.click('[data-notes-open]');
    await x.page.fill('.gaNotes', 'Accept .txt');
    await x.page.click('#gaBack');
    await x.page.click('#gaPlanGo');
    await sleep(400);
    await x.page.click('#gaStart');
    await sleep(500);
    assert.deepEqual(x.posts(/notes$|run$/).map(s => s.at.split('/').pop()), ['notes', 'run']);
    assert.equal(x.posts(/notes$/)[0].body.text, 'Accept .txt');
    await x.page.click(CLOSE);
    await x.go('#/student/9');
    await x.page.fill('#stNotes', 'half a sentence');
    over = true;
    await sleep(2500);
    assert.equal(await x.page.inputValue('#stNotes'), 'half a sentence');
    assert.equal(await x.page.evaluate(() => location.hash), '#/student/9');
    return x;
  },
  async 'one course’s class days never reach another'(b) {
    const book = days => ({ pulled: true, roster: [], meetings: [], marks: {},
      pattern: { weekdays: days, start: '2026-08-24', end: '2026-12-11', skip_breaks: true } });
    const x = await open(b, '#/c/1/attendance', (m, at) => {
      const c = at.match(/attendance\/(\d)/);
      return c ? book(c[1] === '1' ? ['mon', 'wed'] : ['tue', 'thu']) : undefined;
    });
    x.sent.length = 0;
    await x.go('#/c/2/attendance', 900);
    assert.deepEqual(x.sent.filter(s => s.body && s.body.weekdays), []);
    return x;
  },
  async 'a slow student page does not cover the next one'(b) {
    const x = await open(b, '#/', async (m, at) => {
      if (/student\/7$/.test(at)) { await sleep(1200); return { user_id: '7', name: 'Ann Able' }; }
      if (/student\/8$/.test(at)) return { user_id: '8', name: 'Bob Baker' };
      return undefined;
    });
    await x.go('#/student/7', 100);
    await x.go('#/student/8', 1800);
    assert.equal(await x.text('#areaTitle'), 'Bob Baker');
    return x;
  },
  async 'extensions: a refused check can be tried again, and a changed box is said'(b) {
    let bad = true;
    const row = { course_id: '1', course_label: 'A', assignment_id: '5', user_id: '9', name: 'Pat Doe', title: 'HW',
      kind: 'assignment', from_due: '2026-09-01T23:59:00Z', to_due: '2026-09-04T23:59:00Z', source: 'the due date' };
    const x = await open(b, '#/extensions', (m, at, body, job) => {
      if (/students$/.test(at)) return { students: [{ user_id: '9', name: 'Pat Doe', courses: ['A'] }] };
      if (/extend\/courses$/.test(at)) return { courses: [{ course_id: '1', label: 'A' }], default_term: 'F' };
      if (/extend\/plan$/.test(at)) {
        return bad ? { status_code: 400, error: 'The end is before the start.' }
          : job(done({ rows: [row], window: { start: 'a', end: 'b' }, summary: 's', students: [] }));
      }
      if (/apply$/.test(at)) return job(() => ({ state: 'error', needs_confirm: true, confirm: 't', summary: 'Move' }));
      return undefined;
    });
    await x.page.focus('.exPick');
    await x.page.keyboard.press('Enter');
    assert.ok(await x.page.evaluate(() => document.activeElement.classList.contains('exPick')), 'focus kept');
    await x.page.click('#exPlan');
    await sleep(500);
    await x.page.click(CLOSE);
    bad = false;
    await x.page.click('#exPlan');
    await x.page.waitForSelector('#exApply');
    if (await x.page.$(CLOSE)) await x.page.click(CLOSE);
    assert.equal(await x.page.isVisible('#exStale'), false);
    await x.page.fill('#exDays', '7');
    await x.page.dispatchEvent('#exDays', 'change');
    assert.ok(await x.page.isVisible('#exStale'));
    await x.page.click('#exApply');
    await x.page.waitForSelector('#cfNo');
    assert.equal(x.posts(/apply$/)[0].body.days, 3, 'the move is the one in the table');
    return x;
  },
  async 'ticks scope the document push'(b) {
    const items = ['1', '2', '3'].map(i => ({ id: i, key: i, name: i + '.pptx', ext: '.pptx',
      state: 'verified', fetched: true, scanned: true }));
    const x = await open(b, '#/c/1/a11y/pptx', (m, at, body, job) => {
      if (m === 'POST') return job(done({ count: 1, uploads: items, rows: items }));
      return /state$/.test(at) ? { items, summary: { files: 3 }, needs: [] } : undefined;
    });
    const step = async n => {
      await x.page.evaluate(i => document.querySelectorAll('.step')[i].click(), n);
      await sleep(250);
    };
    await step(0);
    await x.page.evaluate(() => document.querySelectorAll('tbody .gwPick input')[1].click());
    await step(1);
    await step(2);
    await x.page.click('[data-act=dry]');
    await sleep(900);
    await x.page.click('[data-act=apply]');
    await sleep(400);
    assert.deepEqual(x.posts(/push$/).map(s => s.body.keys), [['2'], ['2']]);
    return x;
  },
  async 'a cleared due date is left out'(b) {
    const plan = { facts: { start: '2026-08-24', weeks: 2, term: 'F', missing: [], weekday: 'Sunday' }, writes: 2,
      rows: [1, 2].map(w => ({ week: w, module: 'Week ' + w, due_local: '2026-09-0' + w + 'T23:59',
        items: [{ id: String(w), kind: 'assignment', name: 'HW' + w, current: null }] })) };
    const x = await open(b, '#/c/1/tools/dates', (m, at, body, job) => {
      if (/dates\/plan$/.test(at)) return plan;
      if (/state$/.test(at)) return { dates: { plan, weekdays: ['Sunday'] } };
      return /apply$/.test(at) ? job(() => ({ state: 'running' })) : undefined;
    });
    await x.page.fill('.dtProposed >> nth=0', '');
    await x.page.click('#dtApply');
    await sleep(500);
    const said = JSON.stringify(x.posts(/apply$/)[0].body);
    assert.ok(said.includes('2026-09-02T23:59') && !said.includes('2026-09-01T23:59'), said);
    return x;
  },
  async 'a question from the Assistant follows you off its page'(b) {
    let pending = [];
    const x = await open(b, '#/c/1/assistant', (m, at) => {
      if (/state$/.test(at)) return { busy: true, alive: true, events: [], pending: [], quick_jobs: [] };
      if (/events$/.test(at)) return { events: [], seq: 0, busy: true, alive: true, pending };
      return undefined;
    });
    await x.go('#/students', 300);
    pending = [{ request_id: 'r1', kind: 'write', what: 'x', command: 'y', expires_at: Date.now() / 1000 + 600 }];
    await x.page.waitForSelector('#jobDock .jobChip.ask', { timeout: 8000 });
    await x.page.click('#jobDock .jobChip.ask');
    await x.page.waitForSelector('.asstPerm');
    assert.equal(await x.page.$('#jobDock .jobChip'), null);
    return x;
  },
  async 'filled buttons are readable in the dark'(b) {
    const x = await open(b, '#/', () => undefined, 'dark');
    const low = await x.page.evaluate(() => {
      const lum = c => {
        const v = c.match(/[\d.]+/g).slice(0, 3).map(n => +n / 255)
          .map(n => n <= 0.03928 ? n / 12.92 : Math.pow((n + 0.055) / 1.055, 2.4));
        return 0.2126 * v[0] + 0.7152 * v[1] + 0.0722 * v[2];
      };
      const box = document.createElement('div');
      box.innerHTML = '<span class="atStat absent">1</span><button class="atMark absent" aria-pressed="true">A</button>'
        + '<div class="asstPerm"><div class="row"><button class="btn danger">x</button></div></div>'
        + '<span class="tgBadge">1</span><span class="reteachNum">1</span><button class="btn ai">x</button>';
      document.body.appendChild(box);
      return [...box.querySelectorAll('span,button')].map(e => {
        const s = getComputedStyle(e), a = lum(s.color), c = lum(s.backgroundColor);
        return [e.className, (Math.max(a, c) + 0.05) / (Math.min(a, c) + 0.05)];
      }).filter(r => r[1] < 4.5);
    });
    assert.deepEqual(low, []);
    return x;
  },
};

(async () => {
  const browser = await chromium.launch();
  let bad = 0;
  for (const [name, run] of Object.entries(tests)) {
    if (process.argv[2] && !name.includes(process.argv[2])) continue;
    try {
      const x = await run(browser);
      assert.deepEqual(x.errors, []);
      console.log('ok   ' + name);
    } catch (err) {
      bad += 1;
      console.log('FAIL ' + name + '\n     ' + String(err.message).split('\n').slice(0, 8).join('\n     '));
    }
    for (const c of browser.contexts()) await c.close();
  }
  await browser.close();
  process.exit(bad ? 1 : 0);
})();
