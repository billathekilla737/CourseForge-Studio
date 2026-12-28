# CourseForge Studio

An app for Canvas instructors that runs on your own computer. It uses Claude (AI)
to help you grade, make your course accessible, and build course content.

## What it does

It opens on **Today**: who's waiting on you, what needs grading, what the
college wants and when, in every class you teach.

| For the whole job | What it's for |
|---|---|
| **Today** | One list across your classes, most overdue first. It spots when several students are asking the same thing, so you can answer once. |
| **Reach out** | Students who've stopped turning work in or gone quiet, each with a message drafted for you to change and send. It keeps a log of calls, emails and visits. |
| **Extensions** | Tells you whether a student has used up what your rule allows, moves their due date, and writes it down. |
| **Announce** | One announcement to one or several classes, with answers you've saved. |
| **Paperwork** | No-show reports, roster checks, final grades, time sheets. Start from the usual list, or paste an email and let it find the dates. |

| For one class | What it's for |
|---|---|
| **Gradebook check** | Zeros Canvas gave to the whole class, grades you never posted, weights that don't add up, quiz questions that may be keyed wrong. |
| **Publisher grades** | Compares a MyLab or Cengage gradebook with Canvas and copies over the scores you tick. |
| **Final grades** | The letter a student sees beside the letter you'd file, and what you filed. |
| **Roster report** | No-shows and each student's last day of real work, for the attendance roster. |
| **Contact by week** | Announcements, feedback and messages, week by week, for an online-course review. |
| **Outcomes** | Ties outcomes to the work that shows them and counts who met each one. |
| **Ready to open?** | Checks a copied course for last term's name, bad dates, empty quizzes and old access codes. |
| **Grade** | Claude drafts a grade and a short comment for each student, using your rubric. You review everything before it posts. **Grade all** does every assignment with work waiting in one run, then gives you one place to review and push it. |
| **Accessibility** | Fixes pages, PowerPoints, Word files and PDFs to meet ADA and Ally standards. |
| **Build** | Drafts pages, assignments, quizzes and study guides, then places them in a module. |
| **Tools** | Moves due dates to a new term, backs up or copies a course, and tidies the course menu. |
| **Assistant** | Ask for what you want in plain English. It asks before it changes anything. |
| **Attendance** | Mark who was here, late, or absent. |
| **Record** | A log of every change the app makes in your course. |
| **Reports** | A before-and-after accessibility score, and a check that each syllabus has the statements your college requires. |

## Is it safe?

- **You approve every change.** Nothing changes in your Canvas course until you confirm it.
- **Student names stay private.** Names are swapped for codes like `Student-1` before anything goes to the AI. The list of who's who never leaves your computer. A name inside a picture, a video or a handwritten page can't be swapped, so the AI can see those.

## What you need

- A Windows PC
- [Python 3.11 or newer](https://www.python.org/downloads/). When installing, check **Add Python to PATH**.
- [Claude Code](https://claude.com/claude-code), installed and signed in
- A Canvas access token (the app shows you how to get one)

## Install (one time)

1. [Download the ZIP](https://github.com/billathekilla737/CourseForge-Studio/archive/refs/heads/main.zip) and unzip it anywhere.
2. Open the folder that has **CourseForge Studio.vbs** in it.
3. Click the folder's address bar, type `cmd`, and press **Enter**. A black window opens.
4. Paste this line into it and press **Enter**:

   ```
   python -m pip install -r requirements.lock
   ```

## Try it without touching a real class

Double-click **Practice college.cmd**. It opens a made-up college with invented
students and planted problems. It never connects to Canvas, so you can press
anything, or show it to a room.

## Start it

1. Double-click **CourseForge Studio.vbs**.
2. In the small window that opens, click **Open CourseForge Studio**.
3. First time only: click **Connect to Canvas** and paste your token.

Closing the small window shuts the app down.

**Students turning in videos?** Grading those takes one more piece, the video reader. The app offers to install it the first time it starts, and again above any video it can't read yet.

**Updates:** when a new version is out, an **Update** button appears in that small window. Your settings and work are kept.

**Something not working?** Open the black window again (Install, step 3) and run `python -m courseforge doctor`. It checks your Canvas token, your Claude login and the optional tools.

## Learn more

- [Grading guide](docs/GRADING.md)
- [How student names are protected](docs/NAMES.md)
- [The Record, and how to check it](docs/RECORD.md)
- [Everything else: setup from git, command line, settings, developer notes](docs/ADVANCED.md)

---

MIT License. See [LICENSE](LICENSE) and the [third-party notices](docs/THIRD-PARTY-NOTICES.md).

Grades it produces are drafts, and course changes are yours to confirm. You are the instructor of record.
