# To do

## Check the Pearson "submitted nothing" fix

Added 2026-12-04. Code is done (commit "Don't list a zero on a publisher
project as a submission"); what's left is checking it against real data.

Some students showed as submissions on Pearson Grader projects even though
they turned nothing in, most likely students who were given extensions: the
zero posted before the extension stays, and Canvas turns "missing" off.
CourseForge now reads a zero with no file, text or recording on an
external-tool assignment as not turned in.

- [ ] Pull the latest code and restart Studio.
- [ ] Re-sync **Computer Applications XL3G Grader** from Canvas and check the
      extension students now show as not turned in.
- [ ] Same for **Word 2G Grader**.
- [ ] Same for **XL3G Admin**. If it is not a Pearson (external tool)
      assignment, the fix does not cover it and it needs its own look.
- [ ] Anyone still wrongly listed: send Claude that student's entry from
      `submissions.json` in the assignment's data folder (`score`,
      `submitted_at`, `attempt`, `submission_type`).
