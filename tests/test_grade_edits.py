"""Hand edits: what one saves, and whom it saves it for.

An edit is sent with only the fields that were touched. The page used to send
every slider and the comment box as they stood 0.7 seconds later, so a comment
turned an ungraded student into a zero, and pressing Next saved the next
student's scores onto the one just edited.
"""
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from courseforge import curve, gradesync
from courseforge.server import App
from courseforge.store import Store

GRADE_JS = Path(__file__).resolve().parents[1] / "courseforge" / "web" / "js" / "grade.js"
RUBRIC = [{"id": "a", "label": "A", "points": 2.5,
           "ratings": [{"points": 2.5}, {"points": 0.5}, {"points": 0}]},
          {"id": "b", "label": "B", "points": 7.5, "ratings": []}]


class Server(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.app = App.__new__(App)
        self.app.store = Store(self.tmp)
        self.app.cfg = SimpleNamespace(data_dir=str(self.tmp))
        self.app.store.save_draft("1", "2", {
            "rubric": RUBRIC, "points_possible": 10, "students": {
                "10": {"source": "claude", "scores": {"a": 2.5, "b": 4}, "total": 7, "comment": ""},
                "11": {"source": "canvas", "scores": {}, "total": 4.5, "total_only": True},
                "12": {"source": "auto-skip", "total": None}}})

    def edit(self, uid, **body):
        return self.app.edit_student("1", "2", uid, body)

    def test_a_comment_gives_nobody_a_score(self):
        for uid in ("12", "13"):
            entry = self.edit(uid, comment="See me.")
            self.assertFalse(curve.is_scored(entry), uid)
            self.assertEqual(entry["comment"], "See me.")

    def test_a_comment_leaves_a_canvas_grade_alone(self):
        entry = self.edit("11", comment="Nice.")
        self.assertEqual((entry["total"], entry["source"]), (4.5, "canvas"))
        self.assertEqual(curve.final_total(entry, RUBRIC, 10), 4.5)

    def test_one_row_moves_one_row(self):
        entry = self.edit("10", scores={"b": 5})
        self.assertEqual(entry["scores"], {"a": 2.5, "b": 5})
        self.assertEqual((entry["total"], entry["source"]), (7.5, "human"))

    def test_rows_of_another_rubric_are_refused(self):
        with self.assertRaises(ValueError):
            self.edit("10", scores={"x1": 40})
        self.assertEqual(self.app.store.draft("1", "2")["students"]["10"]["total"], 7)

    def test_a_typed_comment_outlives_grading_and_a_pull(self):
        self.edit("12", comment="Mine.")
        self.app.store.put_student("1", "2", "12", {
            "source": "claude", "scores": {"a": 1, "b": 1}, "total": 2, "comment": "Claude's."})
        entry = self.app.store.draft("1", "2")["students"]["12"]
        self.assertEqual((entry["comment"], entry["ai"]["comment"]), ("Mine.", "Claude's."))
        self.edit("13", comment="Mine too.")
        gradesync.merge_canvas_grades(self.app.store, "1", "2", {"13": {
            "canvas_score": 9, "status": "graded"}})
        self.assertEqual(self.app.store.draft("1", "2")["students"]["13"]["comment"], "Mine too.")


class Totals(unittest.TestCase):
    def test_rows_keep_their_halves(self):
        self.assertEqual([curve.row_points(p, RUBRIC[0]) for p in (0.5, 2.5, 9, -1)],
                         [0.5, 2.5, 2.5, 0])
        whole = {"points": 10, "ratings": [{"points": 10}, {"points": 5}]}
        self.assertEqual(curve.row_points(7.4, whole), 7)

    def test_the_total_never_rounds_past_full_marks(self):
        entry = {"source": "claude", "scores": {"a": 2.5, "b": 9}, "total": 11.5}
        self.assertEqual(curve.final_total(entry, RUBRIC, 11.5), 11.5)
        entry["scores"]["b"] = 5
        self.assertEqual(curve.final_total(entry, RUBRIC, 11.5), 8)

    def test_a_grade_entered_in_canvas_is_not_changed(self):
        extra = {"source": "canvas", "total": 22, "total_only": True, "scores": {}}
        self.assertEqual(curve.final_total(extra, RUBRIC, 20), 22)
        half = {"source": "canvas", "total": 7.5, "scores": {"a": 2.5, "b": 5}}
        self.assertEqual(curve.final_total(half, RUBRIC, 10), 7.5)

    def test_a_pull_calls_those_grades_in_step(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp))
            store.save_draft("1", "2", {"rubric": RUBRIC, "points_possible": 10, "students": {}})
            info = {"5": {"canvas_score": 12, "status": "graded"},
                    "6": {"canvas_score": 7.5, "status": "graded",
                          "canvas_rubric": {"a": 2.5, "b": 5}}}
            gradesync.merge_canvas_grades(store, "1", "2", info)
            again = gradesync.merge_canvas_grades(store, "1", "2", info)
            self.assertEqual(again["in_sync"], ["5", "6"])
            self.assertEqual(again["kept"], [])


HARNESS = r"""
let sent = [], fail = null, clock = [];
const el = () => ({ innerHTML: '', dataset: {}, classList: { contains: () => false } });
const nodes = {}; const $ = s => nodes[s] || (nodes[s] = el());
const window = { addEventListener() {} };
const S = { ids: { courseId: '1', assignmentId: 'A' }, view: 'grade',
            ws: { draft: { students: {} } } };
const setTimeout = f => { clock.push(f); return clock.length; };
const clearTimeout = n => { if (n) clock[n - 1] = null; };
const tick = async () => { const run = clock; clock = []; run.forEach(f => f && f()); await saveChain; };
const setStatus = () => {}, renderRoster = () => {}, renderInsights = () => {}, paintLate = () => {};
const finalOf = () => null, earnedOf = () => null, curveDelta = () => 0,
      scoreAdjustNote = () => '', num = String, letterOf = () => '';
const api = async (path, opts) => {
  if (fail) throw fail;
  if (opts) { sent.push([path, opts.body]); return { student: opts.body }; }
  if (hold) await hold;
  return { from: path };
};
let hold = null;
const assert = require('assert');
"""

CASES = r"""
(async () => {
  // Edit Ann, move on, edit Bob: each gets their own words.
  queueSave('ann', { comment: 'for Ann' });
  queueSave('bob', { scores: { r1: 3 } });
  queueSave('bob', { scores: { r2: 4 } });
  S.ids = { courseId: '1', assignmentId: 'B' };        // and the assignment changes too
  await tick();
  assert.deepStrictEqual(sent, [
    ['/a/1/A/student/ann', { comment: 'for Ann' }],
    ['/a/1/A/student/bob', { scores: { r1: 3, r2: 4 } }]]);
  assert.deepStrictEqual(S.ws.draft.students, {});      // A's answers stay out of B
  assert.strictEqual(hasUnsaved(), false);

  // The server is down: the edit is kept and goes out with the next try.
  sent = []; fail = new Error('down');
  queueSave('ann', { comment: 'kept' });
  assert.strictEqual(await flushSaves(), false);
  assert.strictEqual(withUnsaved('ann', { comment: 'old' }).comment, 'kept');
  fail = null;
  assert.strictEqual(await flushSaves(), true);
  assert.deepStrictEqual(sent, [['/a/1/B/student/ann', { comment: 'kept' }]]);

  // An answer for an assignment that is no longer open is dropped.
  let go; hold = new Promise(r => { go = r; });
  const late = loadWorkspace('1', 'B');
  S.ids = { courseId: '1', assignmentId: 'C' };
  go();
  assert.strictEqual(await late, false);
  assert.ok(!S.ws.from);
  hold = null;
  assert.strictEqual(await loadWorkspace('1', 'C'), true);
  assert.strictEqual(S.ws.from, '/a/1/C');

  assert.deepStrictEqual([rowStep({ points: 10 }, 7), rowStep({ points: 2.5 }, 0),
    rowStep({ points: 1, ratings: [{ points: 0.25 }] }, 0), rowStep({ points: 5 }, 3.33)],
    [1, 0.5, 0.25, 0.01]);
})().catch(e => { console.error(e); process.exit(1); });
"""


class Page(unittest.TestCase):
    def setUp(self):
        self.src = GRADE_JS.read_text(encoding="utf-8")

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_edits_go_to_the_student_and_assignment_they_were_made_on(self):
        saves = self.src[self.src.index("const unsaved = new Map();"):
                         self.src.index("/* After a save: the slider's points")]
        loads = self.src[self.src.index("function sameAssignment("):
                         self.src.index("/* A job finished on this assignment.")]
        done = subprocess.run(["node", "-e", HARNESS + saves + loads + CASES],
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr[-2000:])

    def test_one_place_replaces_the_workspace(self):
        """Any other one can put assignment A's students under B's address."""
        self.assertEqual(self.src.count("S.ws = await"), 0)
        self.assertEqual(self.src.count("S.ws = "), 2)       # loadWorkspace, clearWorkspace

    def test_a_push_waits_for_the_last_edit(self):
        for name in ("openPush(only)", "openCurve(only)", "doGrade(only)"):
            at = self.src.index("async function " + name)
            self.assertIn("savedFirst(", self.src[at:at + 200], name)


if __name__ == "__main__":
    unittest.main()
