# Course building rules

These apply to every course, whether a person or an AI is building it. If something here disagrees with `COURSE-BUILD-PLAYBOOK.md`, follow this file. If a rule doesn't fit the course you're working on, ask the instructor before you work around it.

## Planning the course

### 1. Match the difficulty to the course level

Work out from the course code whether this is an intro, intermediate or advanced course. If the code doesn't make it clear, ask the instructor.

Intro courses should be the easiest, and the work gets harder at each level after that. Advanced courses are still community college courses, so don't get carried away. When you aren't sure how hard something should be, show the instructor two or three example versions and let them choose.

### 2. Leave out dates and semesters

Course content gets reused, and a fall class might be a spring class later. In lessons, projects, quizzes and tests, write "Week 3" or "before class this week" instead of a calendar date. Call an earlier course by its name, like "Intro to 3D Modeling," instead of "your fall class."

Don't write "due this week" in a lesson or a session plan either. Due nights move, and the work might land in the next week. Name the project or the quiz and leave the deadline to Canvas.

Real dates belong in the due date settings in Canvas, on the course calendar (rule 11) and in the scheduled messages (rule 18). Dates that are part of the subject are fine, like the year Pong came out.

### 3. Open every course with a syllabus quiz

The syllabus quiz is required, and students need a 100% before any course content unlocks. Let them retake it as many times as they need.

In Canvas, set the module's minimum score to the full point total and make that module a prerequisite for the others. If you add or remove a question later, update the minimum score too.

Don't give it a due date. Canvas takes points off late work by itself (rule 15), so a student who took the quiz late could never reach 100%, and the rest of the course would stay locked.

## Grading

### 4. Automate at least 80% of the grade

At least 80% of the course grade should come from work Canvas scores by itself, like multiple-choice quizzes and tests. Go by the grade weights when you add it up. Essay questions count toward the other 20%, even when they're on a test.

That other 20% should be work that software like CourseForge can grade. Before you decide what students turn in, check that CourseForge can read it. It handles Blender files, Word documents, PDFs and code. It can read a video too, but only as a transcript and some still frames, which is slow and misses most of the motion. For anything made in Blender, have students turn in the Blender file. It can't grade Unity projects.

### 5. Write a rubric for every project

The rubric should have enough detail to grade from without guessing. Score the skills the project teaches and whether the required parts are there, and give partial credit for work that's partly done.

Don't let it punish creativity. A student shouldn't lose points for picking a different style, theme or idea than the example, as long as the work shows the skill.

On a team project, have the file they turn in say who did what, with a line for each teammate.

## Writing and visuals

### 6. Make it sound like a person

Run everything AI writes through the [humanizer](https://github.com/blader/humanizer). It should sound like a person talking to students. The grammar doesn't have to be perfect, but keep it semi-professional.

### 7. Use the Rich template

Build pages in the Rich style: a filled navy header and footer, colored callout boxes and gold borders. The pieces are in `courseforge/knowledge/style-guide.md`. CourseForge starts on the Clean style in both the Build and Accessibility tabs, so switch it to Rich.

The accessibility rules in that guide still apply. Ally may flag the filled areas for "use of color alone." That's an advisory the instructor can review and mark resolved.

### 8. Render images instead of generating them

Use AI-generated images sparingly, because they often don't match what students will end up with. When a page needs an image, model it in Blender on the local machine, render it, and use that.

This matters most in modeling and animation classes. In other classes, ask the instructor whether a full Blender render is worth it.

## Projects

### 9. Walk students through it

If a project is meant to teach something, take students through it from start to finish. Give them each step in order, with the menu, the hotkey or the value to type, and say what they should see when it works. A picture or a description with "now make this" isn't a walkthrough.

Leave time estimates out of graded work.

### 10. Test it with the exact steps students get

Before a walkthrough goes in a course, open the software and do the project yourself using only the instructions on the page. Use the same clicks, hotkeys, menus and values. Don't build it with a script or an MCP server, even though that's faster, because that won't show you where the instructions are wrong.

If a step doesn't work as written, fix it and run through the project again. If you can't open the software where you're working, tell the instructor which steps haven't been tested. Don't call the project done until they have been.

Unity's terms only let an AI use the editor through typed commands. That's enough to check that a project builds and plays, but a person still has to go through the Unity steps by hand on a Windows computer before students get them.

## Finishing the course

### 11. Make the course calendar last

Once the course is done and the instructor has given it the seal of approval, make a calendar for the semester it's being taught. Look the dates up at that point. If the instructor approves the course and forgets about the calendar, remind them.

## Software

### 12. Use Blender and Unity

Blender is the preferred modeling software, and Unity is the preferred engine. Use Blender for models, animation and renders. Use Unity for anything students play, walk around in or put on a headset. The program teaches both in its other classes, so nobody loses class time learning a second engine.

Don't move a course to a different engine or modeling program unless the instructor asks for it. Other software is fine for jobs these two don't do, like Audacity for sound, as long as it's free for students.

Write the steps for the versions the lab has. Right now that's Blender 5.2 LTS and Unity 6.3 LTS.

## Deadlines and attendance

### 13. Give each course its own due night

Many of the same students are in more than one of these courses, so spread the deadlines out. Pick one night for each course and put nearly all of its weekly work there. Right now Audio has Monday, Game Theory has Tuesday, Animation has Wednesday, 3D Modeling has Thursday and Immersive Design has Friday.

Tests and finals can close on other nights, but never have more than two courses due on the same one. Nothing should be due on a day the college is closed.

The due night is also in the syllabus, the first question of the syllabus quiz and the course calendar. If it changes, change all of them.

### 14. Count attendance in every class that meets

Hybrid classes meet in person once a week. Choice classes also meet once a week, and students can come in person or join online. Either one counts, but they have to do one of them. The third absence drops the student from the course.

Online classes don't meet, so attendance goes by the work students turn in. A third missed item drops the student, and that part is the same in every format.

This is how it works right now. Check with the instructor before you build for a new term.

### 15. Let Canvas handle late and missing work

Weekly quizzes and projects can be up to two days late. Tests and the final can't be late at all. Turn on Canvas's late settings so missing work gets a zero and late work loses 10% a day without anybody doing it by hand.

Only turn this on in courses built with these rules. Leave the instructor's older courses alone unless they ask.

When a student is exempt from the final, the instructor has to mark it Excused in the gradebook before it closes. Otherwise Canvas gives them a zero.

## Quizzes and tests

### 16. Give one try on weekly quizzes

Students get one try, and Canvas never shows them the right answers. The syllabus quiz is the only graded quiz they can retake.

### 17. Proctor Test 2 with SmarterProctoring

Test 2 is proctored in every course, including the online ones. Put an access code on it in Canvas, with a different code for each course. The instructor copies the code into SmarterProctoring. Never write a code on a page, in a chat or in this repo.

Students have to schedule their seat at least two weeks before the test opens. Remind the instructor to set the test up on SmarterProctoring's site about a month before it opens, so there's something for them to schedule.

### 18. Schedule the messages ahead of time

Write every message as a Canvas announcement with a post date, and it'll go out at 8:00 AM without anybody having to remember.

Each course gets a welcome message on the day it starts. It says when the first class is, what to do before it, and when the first quiz is due. Send a second one when students need it, like a few days before a first class that comes late, or before a holiday that cancels class. Show the instructor these before you schedule them, because they go out under the instructor's name.

Tests 1 and 3 and the final each get a reminder when they open and one the day before they close. Test 2 gets one that tells students to schedule a seat, one on the last day to do it, and one when it opens.

If a class, a due date or a test moves, fix the messages that mention it. Students only get a message if the course is published by the time it goes out.

## The syllabus and Canvas

### 19. Keep the syllabus to what students need

State outcomes go in word for word. Office hours are by appointment. Credit, lecture and lab hours come from the college's online catalog, which lists them after the course title in that order, so (3,2,2) means 3 credit hours, 2 lecture hours and 2 lab hours.

Keep the accommodation line and the college's Section 504 paragraph the way they are. Don't add anything else about college policy, like how disability services works, complaints or withdrawal grades. The college handles those itself. Leave out headset and motion sickness warnings too, because the instructor covers those in class.

Show the instructor any change to policy wording before it goes in.

### 20. Set up every course the same way

The course menu has Home, Announcements, Syllabus, Modules, Cisco Webex, Discussions, Grades and SmarterProctoring. Hide everything else, then make sure no page tells students to click something you hid.

The syllabus goes in two places, on its page in Start Here and on the Syllabus tab. Keep them the same.

Choice courses also get a Virtual Meeting Link page in Start Here, right after the syllabus.

If students have to turn in a file, make sure Canvas will take it. Set the assignment to file uploads and allow every file type the instructions ask for.

Files that are only for class, like an activity students shouldn't see early, go in a locked folder called Instructor files.

### 21. Keep extra activities optional

A lesson can end with an activity called "Go further." Say at the top that it's extra, it isn't graded, and they don't need it for the quiz. It should use what the lesson taught and give students a way to check themselves. Show the instructor a few examples before you write the rest.

## Working with the instructor

### 22. Ask questions on a page you can read back

When you need more than a couple of answers, put the questions on a web page that saves the answers and the check marks where you can read them. Say on the page that it saves by itself. The instructor shouldn't have to copy anything into the chat.

Put your recommendation on each question, so they can say yes and move on.
