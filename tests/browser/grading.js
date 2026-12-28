// The grading loop in a real browser. Run by tests/test_browser_grading.py.
const { chromium } = require('playwright');
const assert = require('assert');
const base = process.argv[2];
const sleep = ms => new Promise(r => setTimeout(r, ms));

const tests = {
  async 'an edit then Next at once stays with the student it was made on'(p) {
    await p.fill('#cmt', 'for Ann');
    await p.click('#nextS');
    await sleep(1200);
    const d = await draft(p, 11);
    assert.equal(d['101'].comment, 'for Ann');
    assert.equal(d['101'].total, 18);
    assert.equal(d['102'].comment, 'Essay A comment for Bob Baker');
  },
  async 'a comment alone never writes a score'(p) {
    await go(p, '/c/1/a/13');
    await p.fill('#cmt', 'nice');
    await p.click('#roster .rrow[data-uid="104"]');
    await p.fill('#cmt', 'nothing in yet');
    await sleep(1200);
    const d = await draft(p, 13);
    assert.deepEqual(d['101'].scores, { h1: 2.5, h2: 0.5 });
    assert.ok((d['104'] || {}).total == null);
  },
  async 'an edit then another assignment saves into the first'(p) {
    await p.fill('#cmt', 'still Essay A');
    await go(p, '/c/1/a/12');
    await sleep(1200);
    assert.equal((await draft(p, 11))['101'].comment, 'still Essay A');
    assert.equal((await draft(p, 12))['101'].comment, 'Quiz B comment for Ann Able');
  },
  async 'cancelling a confirmation keeps the dialog underneath as it was'(p) {
    await p.evaluate(() => {
      openModal('<input id="keep"><button id="goNow">Go</button>', { label: 'T' });
      document.querySelector('#goNow').onclick = () =>
        askConfirm({ summary: 'Sure?', confirm: 't' }, () => { window.sent = 1; });
    });
    await p.fill('#keep', 'typed');
    await p.focus('#goNow');
    await p.keyboard.down('Enter'); await p.keyboard.down('Enter'); await p.keyboard.up('Enter');
    assert.equal(await p.evaluate(() => window.sent), undefined, 'a held Enter answered it');
    await p.click('#cfNo');
    assert.equal(await p.inputValue('#keep'), 'typed');
    await p.click('#goNow');
    assert.ok(await p.$('#cfNo'), 'the button still works');
  },
  async 'arrow keys in a menu do not change the student'(p) {
    await p.focus('#rosterSort');
    await p.keyboard.press('ArrowDown');
    assert.equal(await p.evaluate(() => S.sel), 0);
    await p.focus('#nextS');
    await p.keyboard.press('Enter');
    assert.equal(await p.evaluate(() => document.activeElement.id), 'nextS');
  },
  async 'markup in the address is not drawn'(p) {
    await p.evaluate(() => { location.hash = '/c/' + encodeURIComponent('1"><h1 id="evil">x</h1>') + '/grade'; });
    await sleep(800);
    assert.equal(await p.$('#evil'), null);
  },
};

const draft = (p, aid) => p.evaluate(async a => (await api('/a/1/' + a)).draft.students, aid);
async function go(p, hash) {
  await p.evaluate(h => { location.hash = h; }, hash);
  await p.waitForFunction(h => S.ws && S.ws.draft && S.ws.draft.synced_at
    && h.endsWith('/' + S.ids.assignmentId), hash);
  await p.waitForSelector('#cmt');
}

(async () => {
  const browser = await chromium.launch();
  let bad = 0;
  for (const [name, run] of Object.entries(tests)) {
    const p = await browser.newPage();
    const errors = [];
    p.on('pageerror', e => errors.push(e.message));
    try {
      await p.goto(base + '/#/c/1/a/11');
      await p.waitForSelector('#cmt');
      await sleep(500);
      await run(p);
      assert.deepEqual(errors, []);
      console.log('ok   ' + name);
    } catch (err) {
      bad += 1;
      console.log('FAIL ' + name + '\n     ' + err.message);
    }
    await p.close();
  }
  await browser.close();
  process.exit(bad ? 1 : 0);
})();
