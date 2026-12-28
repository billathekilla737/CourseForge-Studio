// The desk and the menu, in a real browser against the practice college:
// `python -m courseforge practice`. Run by tests/test_browser_grading.py.
const { chromium } = require('playwright');
const assert = require('assert');

const BASE = process.argv[2];
const ONLY = process.argv[3] || '';
const problems = [];

async function page(browser, over = {}) {
  const ctx = await browser.newContext({ viewport: { width: 1400, height: 900 }, acceptDownloads: true, ...over });
  const p = await ctx.newPage();
  p.setDefaultTimeout(15000);
  p.on('pageerror', e => problems.push(`${p.url()}: ${e.message}`));
  p.on('response', r => {
    // 409 is a course that has not been read yet, and the screen's cue to read it.
    if (r.url().includes('/api/') && r.status() >= 400 && r.status() !== 409) problems.push(`${r.status()} ${r.request().method()} ${r.url()} on ${p.url()}`);
  });
  await p.goto(BASE + '/#/');
  await p.waitForSelector('.dkRow', { timeout: 40000 });
  return p;
}
const go = async (p, hash, sel) => { await p.evaluate(h => { location.hash = h; }, hash); await p.waitForSelector(sel); };
const text = (p, sel) => p.$eval(sel, e => e.innerText);
const yes = async p => { await p.waitForSelector('[data-cf="0"]'); await p.click('[data-cf="0"]'); await p.waitForFunction(() => !document.querySelector('#modalHost').innerHTML || !document.querySelector('#modalHost [data-cf]')); };
const said = (p, re) => p.waitForFunction(r => new RegExp(r, 'i').test(document.querySelector('#status').textContent), re.source);

const EVERY = { '#/': '.dkRow', '#/courses': '.pickRow', '#/inbox': '#ibList', '#/schedule': '#schedBody', '#/students': '#stRiskBox',
  '#/student/1014': '#stTouch h3', '#/reach': '.dkPerson', '#/reach/log': '.dkTable', '#/extend': '#deWho', '#/extensions': '#exPlan',
  '#/announce/4103': '#daText', '#/announce/answers': '#dwNew', '#/paperwork': '.dkRow', '#/settings': '#dsForm', '#/reports': '#rpBody', '#/files': '', '#/batch': '',
  '#/c/4101': '#hubDesk .dkRow', '#/c/4101/grade': '.asgLink', '#/c/4101/check': '.dkFind', '#/c/4101/check/quiz/QUIZ': '.dkAnswers', '#/c/4103/publisher': '#puText',
  '#/c/4101/finals': '#fiForm tr', '#/c/4101/classlist': '#roSign', '#/c/4101/contact': '.dkTable', '#/c/4101/outcomes': '#ouPaste', '#/c/5101/ready': '#reGo', '#/c/5101/check': '#areaBody .dkSide',
  '#/c/4101/attendance': '', '#/c/4101/build': '', '#/c/4101/a11y': '.step', '#/c/4101/tools': '', '#/c/4101/assistant': '', '#/c/4101/record': '' };

const tests = {
  async 'a page opened before Canvas was ever read does the reading'(b) {
    // First, while the server still has nothing: Today must not be the only way in.
    await Promise.all([['reach', '.dkPerson'], ['extend', '#deWho'], ['announce', '.daC']].map(async ([hash, sel]) => {
      const p = await b.newPage();
      p.on('pageerror', e => problems.push(`${hash}: ${e.message}`));
      await p.goto(BASE + '/#/' + hash);
      await p.waitForSelector(sel, { timeout: 40000 });
      await p.close();
    }));
  },
  async 'every screen opens, fits the window and says nothing went wrong'(b) {
    const quiz = (await (await page(b)).evaluate(async () => (await api('/desk/c/4101/gradebook')).quizzes[0].id));
    const all = Object.entries(EVERY).map(([h, s]) => [h.replace('QUIZ', quiz), s]);
    const walk = async (rows, over) => {
      const p = await page(b, over);
      for (const [hash, sel] of rows) {
        try { 
          if (sel) await go(p, hash, sel);
          else { await p.evaluate(h => { document.querySelector('#areaBody').innerHTML = ''; location.hash = h; }, hash); await p.waitForFunction(() => document.querySelector('#areaBody').innerText.length > 60); }
        } catch (_) { problems.push(hash + ' never showed ' + (sel || 'anything')); continue; }
        await p.waitForTimeout(250);
        const bad = await p.evaluate(() => {
          const wide = [...document.querySelectorAll('body>section:not(.hidden)')].filter(e => e.scrollWidth > e.clientWidth + 2).map(e => e.id);
          const said = document.querySelector('#areaBody') && /TypeError|undefined|\[object|NaN/.exec(document.querySelector('#areaBody').innerText);
          return [...wide.map(w => w + ' is wider than the window'), ...(said ? ['shows ' + said[0]] : [])];
        });
        if (bad.length) problems.push(hash + ': ' + bad.join(', '));
      }
    };
    const third = i => all.filter((_, k) => k % 3 === i);
    await Promise.all([walk(third(0)), walk(third(1)), walk(third(2)), walk(all.filter(([h]) => /reach|extend|announce|paperwork|check|finals/.test(h)), { viewport: { width: 420, height: 800 }, colorScheme: 'dark' })]);
  },
  async 'today: put one off, bring it back, tick one done'(b) {
    const p = await page(b);
    const before = await p.$$eval('.dkGroup .dkRow', r => r.length);
    await p.click('.dkGroup .k-mail .dkLater summary');
    await p.click('.dkGroup .k-mail .dkMenu button');
    await p.waitForFunction(n => document.querySelectorAll('.dkGroup .dkRow').length === n - 1, before);
    await p.click('.dkOff summary');
    await p.click('[data-back]');
    await p.waitForFunction(n => document.querySelectorAll('.dkGroup .dkRow').length === n, before);
    await p.click('[data-done="practice2"]');
    await said(p, /done/);
    await p.waitForFunction(() => !document.querySelector('[data-done="practice2"]'));
  },
  async 'one answer for five people'(b) {
    const p = await page(b);
    await p.click('.k-same .dkActs a');
    await p.waitForSelector('#daText');
    assert.match(await p.inputValue('#daTitle'), /starter file/i);
    await p.click('[data-use="0"]');
    assert.ok((await p.inputValue('#daText')).length > 10);
    await p.click('#daGo');
    await p.waitForSelector('#cfNo');
    await p.click('#cfNo');
    assert.ok((await p.inputValue('#daText')).length > 10, 'Cancel keeps what was typed');
    await p.click('#daGo');
    await yes(p);
    await said(p, /posted in 1 course/);
    await p.waitForSelector('.dkGroup');
    assert.equal(await p.$('.dkGroup .k-same'), null);
  },
  async 'an extension follows the rule and ends up on the record'(b) {
    const p = await page(b);
    const used = await p.evaluate(async () => (await api('/desk/exceptions')).rows[0]);
    await go(p, '#/extend/' + used.user_id, '.dkVerdict');
    assert.match(await text(p, '.dkVerdict'), /already used it/);
    await p.selectOption('#deWho', { index: 1 });
    await p.waitForSelector('.dkVerdict.ok');
    await p.fill('#deNote', 'Asked after class');
    await p.click('#deGo');
    await yes(p);
    await p.waitForSelector('#dgText');
    assert.match(await p.inputValue('#dgText'), /You have until/);
    await p.click('#dgClose');
    await p.waitForFunction(() => /Asked after class/.test(document.querySelector('#deRows').innerText));
  },
  async 'reaching out sends the words on the screen and writes it down'(b) {
    const p = await page(b);
    await go(p, '#/reach', '.dkPerson');
    const li = p.locator('.dkPerson').last();
    const name = await li.locator('h2 a').innerText();
    await li.locator('summary').click();
    await li.locator('.drBody').fill('Can we talk on Tuesday?');
    await li.locator('[data-send]').click();
    await p.waitForSelector('#cfTitle');
    assert.match(await text(p, '.cfModal'), /Can we talk on Tuesday/);
    await yes(p);
    await said(p, /1 message sent/);
    await go(p, '#/reach/log', '.dkTable');
    assert.ok((await text(p, '.dkTable')).includes(name));
  },
  async 'the gradebook check fixes what it finds'(b) {
    const p = await page(b);
    await go(p, '#/c/4101/check', '[data-zero="excuse"]');
    await p.click('[data-zero="excuse"]');
    await yes(p);
    await said(p, /done for 1/);
    await p.waitForFunction(() => !document.querySelector('[data-zero]'));
    await p.click('[data-show]');
    await yes(p);
    await p.waitForFunction(() => !document.querySelector('[data-show]') && document.querySelector('.dkFind'));
  },
  async 'publisher scores: compare, then copy only the ticked ones'(b) {
    const p = await page(b);
    await go(p, '#/c/4103/publisher', '#puText');
    const sheet = await p.evaluate(async () => {
      const d = await api('/desk/exceptions'), c = d.courses.find(x => x.id === '4103');
      const a = c.assignments.find(x => /MyLab Chapter 1$/.test(x.name));
      return ['Student Name\t' + a.name, ...c.students.map(s => s.name + '\t100')].join('\n');
    });
    await p.fill('#puText', sheet);
    await p.click('#puGo');
    await p.waitForSelector('.puPick');
    const n = await p.$$eval('.puPick', x => x.length);
    assert.ok(n > 1);
    await p.click('#puAll');
    assert.equal(await p.$$eval('.puPick:checked', x => x.length), 0);
    await p.click('.puPick >> nth=0');
    await p.click('#puApply');
    await yes(p);
    await said(p, /1 score copied/);
    await p.waitForFunction(m => document.querySelectorAll('.puPick').length === m - 1, n);
  },
  async 'final letters are kept, and leaving with unsaved ones asks'(b) {
    const p = await page(b);
    await go(p, '#/c/4102/finals', '#fiFill');
    await p.click('#fiFill');
    await p.evaluate(() => { location.hash = '#/'; });
    await p.waitForSelector('#cfNo');
    await p.click('#cfNo');
    await p.click('#fiForm .btn.primary');
    await p.waitForFunction(() => / filed\./.test(document.querySelector('#areaBody .dkLead').textContent));
    const [d] = await Promise.all([p.waitForEvent('download'), p.click('a[href$="finals.csv"]')]);
    assert.match(d.suggestedFilename(), /\.csv$/);
  },
  async 'outcomes count themselves, the roster gets signed, the course gets checked'(b) {
    const p = await page(b);
    await go(p, '#/c/4101/outcomes', '#ouPaste');
    await p.fill('#ouPaste', '1. Explain how rules shape play\n2. Design a level');
    await p.click('#ouAdd');
    await p.waitForSelector('[data-o="1"]');
    await p.click('[data-o="0"]');
    await p.click('.dkPick input >> nth=0');
    await p.click('#owForm .btn.primary');
    await p.waitForFunction(() => /%/.test(document.querySelector('.dkTable tbody tr').innerText));
    await go(p, '#/c/4101/classlist', '#roSign');
    await p.click('#roSign');
    await p.waitForFunction(() => /signed by/.test(document.querySelector('#areaBody').innerText));
    await go(p, '#/c/5101/ready', '#reGo');
    await p.click('#reGo');
    await p.waitForFunction(() => /another term/.test(document.querySelector('#areaBody').innerText));
  },
  async 'paperwork: add, repeat, find dates in an email, the usual list'(b) {
    const p = await page(b);
    await go(p, '#/paperwork', '#dpNew');
    await p.click('#dpNew');
    await p.fill('#dpTitle', 'Send the lab inventory');
    await p.fill('#dpDue', '2030-01-10');
    await p.selectOption('#dpRepeat', 'monthly');
    await p.fill('#dpSteps', 'Count the machines\nFill in the sheet');
    await p.click('#dpForm .btn.primary');
    await p.waitForFunction(() => /Send the lab inventory/.test(document.querySelector('#areaBody').innerText));
    const row = p.locator('.dkRow', { hasText: 'Send the lab inventory' });
    await row.locator('[data-step="0"]').check();
    await row.locator('[data-done]').click();
    await said(p, /the next one is/);
    await p.click('#dpMail');
    await p.fill('#dmText', 'Please return the equipment form by March 3, 2031. Lunch is at noon.');
    await p.click('#dmDates');
    await p.waitForSelector('#dtGo');
    assert.equal(await p.inputValue('[data-due="0"]'), '2031-03-03');
    await p.check('#dtAll');
    await p.click('#dtGo');
    await said(p, /1 item added/);
    await p.click('#dpStart');
    await p.waitForSelector('#dtGo');
    await p.click('#dtCancel');
  },
  async 'Ctrl+K finds a person, and a saved answer lands in a reply'(b) {
    const p = await page(b);
    await p.keyboard.press('Control+k');
    await p.fill('#findBox', 'bellw');
    await p.waitForFunction(() => /Bellweather/.test(document.querySelector('#findList').innerText));
    await p.keyboard.press('Enter');
    // The address changes before the page does, and a page change closes any open dialog.
    await p.waitForFunction(() => location.hash === '#/student/1014' && S.route.parts[0] === 'student');
    await p.keyboard.press('Control+k');
    await p.waitForSelector('#findBox');
    await p.keyboard.press('Escape');
    assert.equal(await p.$('#findBox'), null);
    const id = await p.evaluate(async () => (await api('/inbox?scope=')).threads[0].id);
    await go(p, '#/inbox/' + id, '#ibManual');
    await p.click('#ibManual');
    await p.waitForSelector('#ibSaved select');
    await p.selectOption('#ibSaved select', { index: 1 });
    assert.ok((await p.inputValue('#ibReply')).length > 10);
  },
  async 'the menu folds, and is a drawer on a small window'(b) {
    const p = await page(b);
    await p.click('#sideFold');
    assert.ok((await p.$eval('#side', e => e.offsetWidth)) < 70);
    await p.click('#sideFold');
    assert.ok((await p.$eval('#side', e => e.offsetWidth)) > 200);
    await p.setViewportSize({ width: 600, height: 800 });
    await p.click('#sideOpen');
    await p.waitForTimeout(300);
    assert.ok(await p.isVisible('#side a[href="#/paperwork"]'));
    await p.click('#side a[href="#/paperwork"]');
    await p.waitForSelector('#dpNew');
    await p.waitForTimeout(300);
    assert.equal(await p.evaluate(() => document.body.classList.contains('sideOut')), false);
  },
};

(async () => {
  const browser = await chromium.launch();
  let bad = 0;
  for (const [name, run] of Object.entries(tests)) {
    if (ONLY && !name.includes(ONLY)) continue;
    problems.length = 0;
    const t = Date.now();
    try {
      await run(browser);
      assert.deepEqual([...new Set(problems)], []);
      console.log(`ok   ${name} (${Date.now() - t} ms)`);
    } catch (err) {
      bad += 1;
      console.log(`FAIL ${name}\n     ${String(err.message).split('\n').slice(0, 14).join('\n     ')}`);
      if (problems.length) console.log('     ' + [...new Set(problems)].slice(0, 8).join('\n     '));
    }
    for (const c of browser.contexts()) await c.close();
  }
  await browser.close();
  process.exit(bad ? 1 : 0);
})();
