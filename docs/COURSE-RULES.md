# Course building rules

These apply to every course, whether a person or an AI is building it. If something here disagrees with `COURSE-BUILD-PLAYBOOK.md`, follow this file. If a rule doesn't fit the course you're working on, ask the instructor before you work around it.

## Planning the course

### 1. Match the difficulty to the course level

Work out from the course code whether this is an intro, intermediate or advanced course. If the code doesn't make it clear, ask the instructor.

Intro courses should be the easiest, and the work gets harder at each level after that. Advanced courses are still community college courses, so don't get carried away. When you aren't sure how hard something should be, show the instructor two or three example versions and let them choose.

### 2. Leave out dates and semesters

Course content gets reused, and a fall class might be a spring class later. In lessons, projects, quizzes and tests, write "Week 3" or "before class this week" instead of a calendar date. Call an earlier course by its name, like "Intro to 3D Modeling," instead of "your fall class."

Real dates belong in the due date settings in Canvas and on the course calendar (rule 11). Dates that are part of the subject are fine, like the year Pong came out.

### 3. Open every course with a syllabus quiz

The syllabus quiz is required, and students need a 100% before any course content unlocks. Let them retake it as many times as they need.

In Canvas, set the module's minimum score to the full point total and make that module a prerequisite for the others. If you add or remove a question later, update the minimum score too.

## Grading

### 4. Automate at least 80% of the grade

At least 80% of the course grade should come from work Canvas scores by itself, like multiple-choice quizzes and tests. Go by the grade weights when you add it up. Essay questions count toward the other 20%, even when they're on a test.

That other 20% should be work that software like CourseForge can grade. Before you decide what students turn in, check that CourseForge can read it. It handles Blender files, Word documents, PDFs and code. It can read a video too, but only as a transcript and some still frames, which is slow and misses most of the motion. For anything made in Blender, have students turn in the Blender file. It can't grade Unity projects.

### 5. Write a rubric for every project

The rubric should have enough detail to grade from without guessing. Score the skills the project teaches and whether the required parts are there, and give partial credit for work that's partly done.

Don't let it punish creativity. A student shouldn't lose points for picking a different style, theme or idea than the example, as long as the work shows the skill.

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

### 10. Test it with the exact steps students get

Before a walkthrough goes in a course, open the software and do the project yourself using only the instructions on the page. Use the same clicks, hotkeys, menus and values. Don't build it with a script or an MCP server, even though that's faster, because that won't show you where the instructions are wrong.

If a step doesn't work as written, fix it and run through the project again. If you can't open the software where you're working, tell the instructor which steps haven't been tested. Don't call the project done until they have been.

## Finishing the course

### 11. Make the course calendar last

Once the course is done and the instructor has given it the seal of approval, make a calendar for the semester it's being taught. Look the dates up at that point. If the instructor approves the course and forgets about the calendar, remind them.

## Software

### 12. Use Blender and Unity

Blender is the preferred modeling software, and Unity is the preferred engine. Use Blender for models, animation and renders. Use Unity for anything students play, walk around in or put on a headset. The program teaches both in its other classes, so nobody loses class time learning a second engine.

Don't move a course to a different engine or modeling program unless the instructor asks for it. Other software is fine for jobs these two don't do, like Audacity for sound, as long as it's free for students.

Write the steps for the versions the lab has. Right now that's Blender 5.2 LTS and Unity 6.3 LTS.

## What this changes in the playbook

- Sections 4 and 9 grade hands-on work as complete or incomplete from a checklist. Use a rubric now (rule 5).
- Section 11 plans a GDevelop prototype for IMT 1213. Unity is the preferred engine now (rule 12).
- Section 12 sets the syllabus quiz minimum at 15. It should be the full point total, whatever that is for the course (rule 3).
- Section 14 says software steps were written from memory. They have to be tested now (rule 10).
- Section 16 lays out the calendar early. You can still check the term dates while you plan, but the calendar students see gets made at the end (rule 11).
- The HTML helpers in the appendix build the Clean style. Use the Rich pieces from the style guide (rule 7).
