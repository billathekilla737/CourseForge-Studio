"""The desk: what an instructor has to do, across every course, in one place.

The rest of the Studio is organised by what it can do to a course. This is
organised by what is waiting on the person teaching it: work to grade, students
waiting for an answer, paperwork with a date on it, grades that look wrong,
people who have gone quiet, and the record a college asks for afterwards.

`sweep` reads Canvas once and keeps what it read. Everything else here works
from that copy, so a page opens at once and says how old it is. Nothing in this
package writes to Canvas without the confirm gate, and what a person reads is
worked out by rules written here, not by a model.
"""
