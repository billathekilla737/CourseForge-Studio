# Course Build Playbook

What was learned building the Spring 2027 courses with Claude. Hand this file back at the start of a new session so the next build starts from here.

Written 2026-12-03, updated 2026-12-24. Instructor: Zachary Garris, Simulation and Game Design Technology, Mississippi Gulf Coast Community College (MGCCC).

## 1. How to use this

The rules are in `COURSE-RULES.md`, and this file is the how-to. If the two ever disagree, follow the rules.

Give Claude both files and say which course to build or change. Claude should read them fully, then check the live Canvas shell before trusting the course snapshot in section 13, because course state changes. Every date must be looked up fresh (section 3).

## 2. Where things are

- Canvas host: `mgccc.instructure.com`. The cloud environment injects the API token; no key is needed in commands.
- State curriculum source: `https://www.mccb.edu/curriculum/50.0411` (Mississippi Community College Board framework, Simulation and Animation Design, current year 2025). The host `www.mccb.edu` is on the environment's allowed list. Each course block has the description, hours and nested Student Learning Outcomes.
- CourseForge Studio repo: `billathekilla737/CourseForge-Studio-app`. Useful parts: `courseforge/content/check_style.py`, `check_quiz.py`, `courseforge/knowledge/academic-calendar.md`, `canvas-api-gotchas.md`.
- Humanizer rules: `https://github.com/blader/humanizer` (`SKILL.md`), reachable through `raw.githubusercontent.com`.

Lab (room O109): every station has a high-end gaming laptop, two monitors and headphones. No licensed DAWs. Recording uses the laptop's built-in microphone. Meta Quest headsets and Unity are used for XR.

## 3. Dates: always look them up

Never take a date from this file, from an earlier build, or from memory. Term starts, breaks, finals weeks and grade deadlines move every year. Pull them fresh for the term being built, and say in the report where each one came from.

| What | Where to get it |
|---|---|
| Term start, breaks, finals week | The MGCCC academic calendar: `https://mgccc.edu/about/academic-calendar/` |
| Online term begin and "classes end and grades due" dates | The MGCCC eLearning calendar: `https://mgccc.edu/elearning/elearning-calendar/` |
| The same dates in a form scripts can read | `courseforge/knowledge/academic-calendar.md` in the Studio repo (its JSON block), used by `courseforge/courseops/calendar.py` and `due_dates.py`. It is a snapshot: confirm it against the two pages above and update it before relying on it. |
| CRN, credit hours, format, term, meeting days, times and room | The MyGulfCoast schedule page, `https://mygulfcoast.mgccc.edu/pages/all-schedules`: choose Harrison County Campus and type Garris in the filter box. If that can't be read, ask the instructor for the schedule rows. |
| Credit, lecture and lab hours | The college's online catalog, `https://mgccc.edu/programs/course-catalog/`, which has a page for each course. The three numbers after the title are credit, lecture and lab hours, in that order. |
| Final grades due to the college | The academic calendar's "final grades due" lines. Online terms and campus terms have different dates. |
| Which term a shell belongs to | The Canvas course `start_at`. Do not use `end_at`: it is a padded access date and can sit two weeks past the real deadline. |
| Withdrawal deadline | The academic calendar. Don't print the date in a syllabus; point to the calendar. |

Other things that change and must be looked up, not copied from here: the state framework's current year and wording, whether the college still uses SmarterProctoring, software version numbers, and Canvas course ids.

The cloud environment allows `mgccc.edu`, `www.mgccc.edu` and `mygulfcoast.mgccc.edu` (added Dec 2026). If a source still can't be reached, ask for the host to be allowed or ask the instructor for the dates. Don't fill the gap with last year's.

**Finals close a week before grades are due.** The grades-due date on the academic calendar is the instructor's deadline to turn grades in to the college, not the students' deadline. Every final exam must close at least seven days before it, so there is time to grade the written questions and submit. Close Test 3 at least two full days before the final opens, so there's time to send the exemption notices. Give each course's final its own closing day (rule 13). On campus, the last class meeting falls in final week and is the review session.

Once the dates are in hand, lay every meeting day against the breaks before writing anything. A holiday can remove a week's only class meeting.

## 4. What the instructor wants

These came from direct instruction or correction. Follow them without being asked again.

- **Less writing, less grading.** Fall had too much writing, too many stacked assignments and too little accountability. Default to auto-graded work.
- **One graded item a week per course**, about an hour. Two at most in a heavy week.
- **Explain the why.** Lessons must give the reason an idea works (the psychology, the physics, the history), not just the definition.
- **Humanizer rules and the banned-word list apply to everything students read.** No em or en dashes. Plain instructor voice.
- **Hands-on work gets a rubric** (rule 5), and software like CourseForge should be able to grade it (rule 4).
- **Flipped classroom for campus courses.** Students read and do the activity before class. No lecture longer than 10 minutes.
- **Finals include written questions.** 40 multiple-choice plus 4 written, 90 minutes.
- **Only free software.** No FL Studio, Ableton or other licensed tools.
- **Never mention laptop loans** on a student-facing page. The instructor lends laptops only on real need. Pages say: "If you don't have a computer you can use outside class, talk to me in the first week."
- **State outcomes go in the syllabus word for word.** The instructor considers some of them poor and plans to get them changed, but courses must stay close to them. The framework says its content is about 75% of course time and 25% is local.
- **The instructor has little audio experience.** Audio materials must be usable by a non-specialist.
- **Unpublished always.** Never publish. Never use "publish all": instructor-only modules must stay hidden.
- **Ask before editing wording the instructor cares about** (syllabus policy text). Show a preview first.

## 5. Accountability rules (in every syllabus)

- Weekly work is due at 11:59 PM Central on the course's own due night (rule 13). Two-day late window at 10 points per day, then it locks. Tests and the final have no late window.
- A miss is a graded item that locks with nothing turned in. Two misses is a written warning. The third is a drop ("will be dropped", not "may").
- Extensions only in writing, in advance.
- Campus sections: two absences permitted, the third drops. In Choice sections, joining online counts as being there (rule 14).
- Final exam exemption: course grade of 90% or higher when the last unit test closes.
- Zero-tolerance AI and cheating section, copied from the existing syllabi.
- Communication section (added Dec 2026), right after Professional Conduct: workplace standard for all messages, correct grammar, no texting shorthand; emails about a problem must give the assignment, the problem, what was tried, and screenshots. Response time is stated as 48 hours, not counting weekends and college holidays, and not every message gets a reply. Don't call it college policy.
- Professional Conduct section (added Dec 2026). It sits between Attendance and Participation and Tests and the Final Exam. It says a student "may be dropped" for unprofessional behavior, lists examples (disrespectful or harassing language; knowingly false statements or misrepresenting what another person said; disrupting class; refusing directions or lab safety rules; misusing equipment; on team projects, not communicating or doing agreed work), says disagreeing with someone is not unprofessional, and says a written warning usually comes first. Online courses drop the lab and team bullets. The reasoning: a drop must rest on dishonesty or abuse, never on the fact of a complaint, or it reads as retaliation.

## 6. Course structure

1. **Start Here** module: Welcome, Course Syllabus, How This Course Works, Course Calendar, Syllabus Quiz. Choice courses have a Virtual Meeting Link page after the syllabus. The quiz has 19 questions at 1 point (15 on course rules, 4 on communication), unlimited attempts, and a module requirement of minimum score 19. Every other student module has Start Here as its prerequisite.
2. **Lesson weeks**: one lesson page and one graded item (a quiz, or a project in project weeks).
3. **Three units**, each ending in a review page and a unit test. Test 2 is proctored through SmarterProctoring in every course (rule 17).
4. **Review week**: Final Exam Study Guide and an ungraded 25-question Practice Final.
5. **Final Exam** module.
6. **Instructor Only (do not publish)** module, last, no prerequisite: weekly session plans (campus courses), the final's written-question grading guide, and Instructor Notes where the subject is outside the instructor's field.

Assignment groups with weights turned on. Used so far: Game Theory 5/25/10/40/20 (syllabus quiz, quizzes, prototype, tests, final) and 5/30/15/30/20 in the other four (syllabus quiz, quizzes, projects, tests, final).

## 7. Lessons

- 900 to 1,300 words, same HTML markup as existing pages (appendix).
- A blue "This week:" callout stating what the student will be able to do.
- Concept sections that include the why, with named research where Claude is confident of it.
- A **Try it** activity with a deterministic result: a count, a value, or what happens when one thing changes. Prefer activities that need nothing but the free software or household items.
- "Check yourself" questions with answers below, ungraded.
- Campus lessons end the Try it with a line to do it before class and keep the files.
- Optional: a "Go further" activity after the answers, marked as extra and ungraded (rule 21).

## 8. Quizzes and tests

- Weekly quiz: 10 multiple-choice at 10 points, one attempt, right answers never shown, no time limit, open notes. Four of the ten are about the Try it and can only be answered by doing it.
- Unit test: 25 questions at 4 points, 45 minutes, one attempt, closed notes, opens at the start of its week, locks at its due time, correct answers hidden until it closes.
- Final: 40 multiple-choice at 2 points plus 4 essay questions at 5 points, 90 minutes. Canvas turns a test in when it closes, even if the student has time left, so tell students when to start on the last day. It closes at least a week before final grades are due to the college (section 3). Written questions come last, each gives a short situation and says "Answer in four to six sentences." The study guide carries two sample written questions with model answers. The instructor module carries a grading guide: model answer, what earns each point, weak answers.
- **Write application questions, not recall.** A good question gives a new situation the lesson didn't contain and uses other course terms as wrong answers. "Why" questions that restate the lesson are still recall.
- **Never let the longest option be the correct one by habit.** Keep it under about 25% per quiz (30% at most). Fix by lengthening a distractor.
- **Spread stored correct-answer positions evenly across A to D**, no letter three times in a row, and set `shuffle_answers` true on every quiz.
- Exactly one correct answer. Four distinct options.

## 9. Hands-on work

- 100 points, graded with a rubric. Set it to file uploads and allow only the file types the instructions ask for.
- Require the student's name in the artifact (on screen, on a card, spoken) so it can't be copied.
- State outcomes that say "produce" or "create" are carried by these submissions.
- Methods for auto-grading hands-on work: have the student do the work, then answer quiz questions whose answers exist only in their finished file; give starter files with a deterministic result; use the proctored test as a timed practical.

## 10. Session plans (campus courses)

One unpublished page per week, titled "Week N Session Plan: topic". Sections in order: At a glance (state outcome, session date and time, what's due); Students arrive having done; You need; the session as a Minutes | What happens | What you do table (three entry questions with answers, Try it debrief with the expected result, hands-on task, share-out and exit question); a Thursday work block card for Tuesday/Thursday courses, or project studio inside the session for longer ones; What to watch for; If time runs short; After class.

- Plan to the real session length from the schedule row, leaving a few minutes spare. In Spring 2027 that was 80 minutes for the Tuesday courses and about 110 for Monday and Wednesday.
- The session for Week N is the meeting that falls inside Week N's calendar dates. Students read lesson N before it.
- Weeks with no meeting (term start, holidays) get a short plan: why, what students do alone, what to post, where the essential activity is picked up.
- The first meeting of a 13-week course falls on day two or three, so it's a cold start: do the Try it in class.
- **Due dates were left after class on purpose.** Moving quizzes to before class would stack them on test deadlines. The entry questions are the readiness check.

## 11. State outcomes: what was found

- IMT 1213: the state outcomes require a 2D engine prototype, sprite sheet animation, a team game and a compiled build. The course covers them lightly: a tools section, genres and interface sections, and a Unity prototype. The team game is the one sub-item left to the local 25%.
- IMT 2743: the state title is "Integrated Extended Reality (XR) Experience". It's a team project course (proposal, planning documents, working XR build).
- IMT 1113: the state lists only IMT 1114 at 4 credits. The college runs 1113 at 3 credits. The college catalog lists it as (3,2,2), which is 60 contact hours.
- IMT 2783: listed under a typo, "IMT 2738", in the course descriptions. Two one-line outcomes.
- IMT 1523: materials, textures, UV mapping, node shaders, rendering with default lights and HDRI. The Fall intro course (IST 2824, Canvas 734975) already taught much of this and has its own problems (14 projects, 5-question recall quizzes, missing NURBS and deformers, inconsistent tests).
- Animation and Game Theory overlap on game history and player motivation.
- The catalog lists IMT 1213 as (3,3,0), which is 45 contact hours.
- The catalog lists IST 2824 as the prerequisite for IMT 1113 and IMT 1523. The syllabi say "Instructor Approved."

## 12. Canvas technical notes

- Page and description HTML: inline styles only, from the brand palette. Canvas adds a `<link>` and `<script>` wrapper on read; strip them before comparing or re-sending. Studio's style checker rejects `<em>`.
- Unpublished Classic Quizzes return stale values on GET (question count, points, attempts). Trust the PUT response, or read `/quizzes/:id/questions`. Question `position` reads back empty while unpublished.
- Create a quiz, then POST each question. Multiple choice needs `answers` with `answer_text` and `answer_weight` (100 or 0). Essay questions use `question_type: essay_question` with no answers; Canvas leaves the score incomplete until graded in SpeedGrader.
- Gate: PUT the Syllabus Quiz module item with `completion_requirement {type: min_score, min_score: <the quiz's full point total>}`; PUT each other module with `prerequisite_module_ids`.
- Dates: build them in `America/Chicago` with a time zone library and send ISO strings, so daylight time is handled for you. Lock date for weekly work is due plus two days.
- Tests: `show_correct_answers_at` set to the lock time.
- A course can hold its syllabus in two places: a page and the Syllabus tab (`syllabus_body`). All five courses have both, so change both.
- Course thumbnail: copy the file into the new course (`POST /folders/:id/copy_file`), then set `course[image_id]`.
- Late settings: `POST /courses/:id/late_policy` the first time and `PATCH` after that. A 404 on GET means none are set. They also dock a late Syllabus Quiz, which would block the 100% gate, so clear that quiz's due date first (`due_at: null`).
- Menu: `PUT /courses/:id/tabs/:tab_id` with `hidden` and `position`. Home stays first and Settings can't be hidden.
- Access codes: `quiz[access_code]`. A GET returns the code in plain text, so mask it before you log or save anything.
- Announcements can't be saved as drafts. Send `delayed_post_at` in the same request that creates one. Canvas still says `published: true`, so check with `/announcements?active_only=true`, which leaves out the ones that haven't posted yet.
- Uploading over a file gives it a new id. Canvas pointed the existing links at the new file, but check them.
- Moving a quiz's dates moves them on its gradebook assignment too.
- A table can't go inside a `<p>`. Canvas splits the paragraph.
- Renaming a course takes admin rights. Canvas answers 200 and leaves the old name.
- Canvas answers 429 when too many requests come in at once. Two or three courses at a time is fine.
- After every write, read back and compare text. Capture all due and lock dates before a change and confirm they're identical after.

## 13. State of each course on 2026-12-24

This section is a record of one term. Don't reuse its ids, dates or times for another term.

Spring 2027 grades are due Fri Apr 30 at noon for Game Theory and Fri May 7 at noon for the four campus courses. All five courses had their due dates moved on 2026-12-24 so each one has its own due night. The Course Calendar page in each course has the current dates.

| Course | Canvas id | CRN | Format | Term | Meets |
|---|---|---|---|---|---|
| IMT 1213 Game Theory and Mechanics | 751974 | 24087 | Online | Jan 19 to Apr 29 (15-week online) | none |
| IMT 2743 Immersive Design Principles | 752575 | 24012 | Hybrid | Jan 13 to May 7 (full term) | Tue 11:00 to 12:20, O109 |
| IMT 1113 Intro to Animation and Sim Design | 752651 | 24016 | Hybrid | Jan 13 to May 7 | Mon 10:00 to 11:53, O109 |
| IMT 1523 Intermediate 3D Modeling | 751468 | 24010 | Choice | Feb 1 to May 7 (13-week) | Tue 9:30 to 10:50, O109 |
| IMT 2783 Audio for Simulation and Games | 752655 | 24011 | Choice | Feb 1 to May 7 (13-week) | Wed 10:00 to 11:53, O109 |
| IST 2594 Advanced C# (online) | 751079 | 22302 | Online | Jan 19 to Apr 29 | not built |
| CSC 1123 Computer Applications I (online) | 752858 | unknown | Online | unknown | not built |

In Spring 2027, courses scheduled Tuesday and Thursday met on Tuesday only. Thursday at the same time was student work time with no class and no attendance. Hybrid and Choice classes both met once a week. Ask whether that still holds.

The first five are built and unpublished. They all have the late settings, the standard menu, an access code on Test 2, and first-day messages and test reminders that are already scheduled.

- **Game Theory**: 8 quizzes, 3 tests, Unity prototype, final, 8 optional "Go further" activities. Games used: 2048, Nim, Cookie Clicker, rock-paper-scissors, Pig, A Dark Room, Hextris, tic-tac-toe.
- **Immersive Design**: 7 quizzes, 4 team milestones (Proposal, Planning Packet, First Playable, Final Build), 15 session plans.
- **Animation**: 7 quizzes, 4 Blender projects (Bouncing Ball, Overlapping Action, Original Shot, Portfolio Reel), 15 session plans.
- **3D Modeling**: 5 quizzes, 3 projects (Material Set, Textured Asset, Two Renders), 12 session plans.
- **Audio**: 5 quizzes, 3 ungraded practice quizzes, an export assignment, 3 projects (Clean Voice Line, Sound Effect Set, Game-Ready Sound Pack), 12 session plans, Instructor Notes.

Open items: setting up each Test 2 on SmarterProctoring's site; course names, which a Canvas admin has to change; one run of every software activity on a lab computer; publishing, which the instructor does.

## 14. Limits of the cloud session

- Game sites, software sites and most of the web are blocked. Blender 5.2, Audacity 4 and LMMS did run in the cloud session, and their steps were followed by hand on Linux. Unity's were run by typed command (rule 10). None of it has been tried on a lab computer. Game facts were checked against open-source code on GitHub where it existed.
- Pages can be drawn with the installed Chromium. Pictures stored in Canvas don't load there, because Canvas serves them from a host this environment doesn't allow.
- Named studies, dates and numbers in lessons are from memory.
- Scratch files are temporary. The build scripts are not saved anywhere durable.
- Parallel workers use a lot of the account's usage allowance. Three stopped mid-task once when the 5-hour limit was hit; they resume cleanly, but check Canvas state first.

## 15. Mistakes made, so they aren't repeated

1. Rebuilt a course calendar from a summary instead of reading the Canvas shell, and got the weeks wrong. Read the shell first.
2. Built Game Theory against the local syllabus outcomes before pulling the state outcomes. Pull the state framework before designing.
3. Made the longest option the correct answer in up to 7 of 10 questions. Audit length bias before pushing.
4. Wrote "why" questions that were recall with weak distractors. Use new scenarios and real course terms as distractors.
5. Wrote session plans for assumed session lengths, then rewrote them when the real schedule arrived. Get days, times and CRNs before writing plans.
6. Assumed credit hours from the state framework when the college's differ. Ask for the schedule row.
7. Edited a page directly in Canvas when Studio may keep its own copy. Say so when that happens.
8. Wrote one term's breaks and term dates into this playbook as if they were facts to reuse. Dates are looked up every time (section 3).
9. Scheduled finals to close two days before grades were due. The grades-due date is the instructor's deadline, so finals close a week earlier (section 3).
10. Moved a course to Godot when the program teaches Unity. Ask before changing the engine (rule 12).
11. Wrote student pages as if they were talking to the instructor. Read every page the way a student would.
12. Wrote "due this week" in lessons, and it stopped being true when the due nights moved (rule 2).
13. Built a page that saved the instructor's answers and never said so, so the answers got pasted into the chat by hand (rule 22).

## 16. Build order that works

1. Read the Canvas shell, the schedule row, last term's offering and the state framework.
2. Pull the term dates and breaks from the academic calendar (section 3) and check them against the real meeting dates. The calendar students see gets made at the end (rule 11).
3. Write lessons, then quizzes, then tests, then projects, then plans.
4. Run `check_style`, `check_quiz`, the tells scan, and the length and position audit.
5. Push unpublished. Read everything back and compare.
6. Set up the menu, Syllabus tab, late settings, Test 2 code, first-day messages and test reminders (rules 15 to 20).
7. Report what was built, what was assumed, and what couldn't be verified.

## Appendix: HTML helpers

These build the Clean style. For new pages, use the Rich pieces in `courseforge/knowledge/style-guide.md` (rule 7). Replace the course code and name.

```python
"""HTML helpers that reproduce the markup already used in the IMT 2743 shell."""
import html

WRAP = ("<div style=\"max-width: 980px; margin: 0 auto; font-family: Inter, 'Segoe UI', Roboto, Helvetica, Arial, "
        "sans-serif; line-height: 1.55; color: #2c3a4d;\">")
CARD = ('<div style="margin-top: 18px; padding: 18px; border-radius: 8px; border: 1px solid #d7dce3; '
        'border-top: 4px solid #E9A821;">')


def hero(eyebrow, title, sub):
    return ('<div style="padding: 24px; border-radius: 8px; border: 1px solid #d7dce3; border-top: 5px solid #E9A821;">'
            f'<div style="font-size: 13px;  color: #4b5563;">{eyebrow}</div>'
            "<h2 style=\"margin: 6px 0 4px; font-size: 30px; font-family: Georgia, 'Times New Roman', serif; "
            f'color: #061E3F;">{title}</h2>'
            f'<p style="margin: 0; font-size: 15px; color: #4b5563;">{sub}</p></div>')


def callout(label, text):
    return ('<div style="margin-top: 18px; padding: 10px 12px; border-radius: 8px; border: 1px solid #d7dce3; '
            f'border-left: 4px solid #236192; font-size: 14px;"><strong style="color: #061E3F;">{label}</strong> {text}</div>')


def p(text):
    return f'<p style="margin: 0 0 10px; font-size: 14px;">{text}</p>'


def ul(*items):
    lis = "".join(f'<li style="margin-bottom: 4px;">{i}</li>' for i in items)
    return f'<ul style="margin: 0 0 10px; padding-left: 18px; font-size: 14px;">{lis}</ul>'


def label(text):
    return f'<div style="margin: 10px 0 4px; font-size: 14px;"><strong style="color: #061E3F;">{text}</strong></div>'


def term(name, text):
    return f'<div style="margin-bottom: 6px; font-size: 14px;"><strong style="color: #061E3F;">{name}:</strong> {text}</div>'


def link(url, text):
    return f'<a href="{url}" style="color: #1565C0; text-decoration: underline;">{text}</a>'


def card(title, *blocks):
    return (CARD + '<h3 style="margin: 0 0 12px; font-size: 19px; color: #061E3F;">'
            f'<span style="border-bottom: 2px solid #E9A821; padding-bottom: 6px;">{title}</span></h3>'
            + "".join(blocks) + "</div>")


def alert(title, *blocks):
    return ('<div style="margin-top: 18px; padding: 14px 16px; border-radius: 8px; border: 1px solid #f3c2c8; '
            'border-left: 5px solid #C11F31;"><div style="font-size: 15px; color: #C11F31;  margin-bottom: 6px;">'
            f'&#9888; {title}</div>' + "".join(blocks) + "</div>")


def footer(where, nxt):
    return ('<div style="margin-top: 18px; padding: 16px 18px; border-radius: 8px; border: 1px solid #d7dce3; '
            'border-top: 5px solid #E9A821;"><div style="font-size: 14px;">IMT 2743 &middot; '
            f'<strong>Immersive Design Principles</strong> &middot; {where}</div>'
            f'<div style="margin-top: 8px; font-size: 13px;">{nxt}</div></div>')


def page(eyebrow, title, sub, where, nxt, *blocks):
    return WRAP + hero(f"IMT 2743 &middot; {eyebrow}", title, sub) + "".join(blocks) + footer(where, nxt) + "</div>"


def check(questions, answers):
    n = lambda xs: ul(*[f"{i}. {x}" for i, x in enumerate(xs, 1)])
    return (card("Check yourself", p("Not graded. Try these before you scroll down to the answers."), n(questions))
            + card("Answers", n(answers)))


def quiz_desc(eyebrow, title, sub, where, nxt, *bullets):
    return page(eyebrow, title, sub, where, nxt, card("How it works", ul(*bullets)))


def Q(text, *answers):
    """Multiple choice. The first answer is the correct one."""
    return {"text": text, "type": "multiple_choice_question", "answers": list(answers)}


def TF(text, truth):
    return {"text": text, "type": "true_false_question", "truth": truth}


def esc(s):
    return html.escape(s, quote=False)


def table(head, rows):
    cell = 'border: 1px solid #d7dce3; padding: 6px; text-align: left; vertical-align: top;'
    h = "".join(f'<th scope="col" style="{cell} color: #061E3F;">{x}</th>' for x in head)
    r = "".join("<tr>" + "".join(f'<td style="{cell}">{x}</td>' for x in row) + "</tr>" for row in rows)
    return (f'<table style="width: 100%; border-collapse: collapse; font-size: 14px; margin: 0 0 10px;">'
            f'<thead><tr>{h}</tr></thead><tbody>{r}</tbody></table>')
```
