"""Courses shown under Revisel. A course is one rating topic whose questions are grouped into units
that follow the order of the lecture notes. Any question topic that is not a course belongs to Practicel."""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Unit:
    slug: str
    title: str
    week: str                      # teaching week(s); "" for material beyond the notes
    section: str                   # section numbers in the notes
    notes_pages: tuple[int, int]   # inclusive page range in the notes PDF; (0, 0) if not in the notes


@dataclass(frozen=True)
class Course:
    topic: str                     # Question.topic / Rating.topic
    title: str
    code: str
    subject: str                   # "physics" | "mathematics": sets the examiner's standards
    blurb: str
    units: list[Unit] = field(default_factory=list)

    def unit(self, slug: str) -> Unit | None:
        return next((u for u in self.units if u.slug == slug), None)


EM1 = Course(
    topic="electromagnetism_1",
    title="Electromagnetism 1",
    code="PHYS20141",
    subject="physics",
    blurb="Vector calculus to waves in matter, in the order of your lecture notes.",
    units=[
        Unit("vector_calculus", "Vectors and vector calculus", "1", "1.1-1.2", (2, 8)),
        Unit("delta_poisson", "Delta functions and Poisson's equation", "1", "1.3-1.4", (9, 12)),
        Unit("continuity", "Currents and the continuity equation", "2", "2.1", (14, 15)),
        Unit("maxwell_equations", "Maxwell's equations in vacuum", "2", "2.2.1-2.2.6", (16, 21)),
        Unit("electrostatics", "Electrostatics", "3", "2.2.7, 2.3.1", (21, 25)),
        Unit("magnetostatics", "Magnetostatics and the vector potential", "3", "2.3.2", (24, 27)),
        Unit("field_calculations", "Calculating E and B fields", "4", "2.4", (28, 31)),
        Unit("dipoles", "Electric and magnetic dipoles", "4", "2.5", (32, 36)),
        Unit("potentials_gauge", "Potentials and gauge freedom", "5", "2.6.1", (36, 38)),
        Unit("relativity", "Fields and special relativity", "5", "2.6.2-2.6.4", (38, 43)),
        Unit("conductors_images", "Conductors and the method of images", "5", "3.1-3.2", (45, 48)),
        Unit("capacitance_polarization", "Capacitance and polarization", "7", "3.3-3.4", (48, 54)),
        Unit("dielectrics", "Dielectrics, D and interfaces", "8", "3.5-3.6", (55, 60)),
        Unit("inductance_magnetization", "Inductance, dia- and paramagnetism", "8", "3.7-3.9", (61, 65)),
        Unit("magnetic_media", "H, magnetic media and interfaces", "9", "3.10-3.11", (65, 66)),
        Unit("ferromagnetism", "Ferromagnets, hysteresis and electromagnets", "9-10", "3.12-3.14", (66, 73)),
        Unit("wave_equation", "The electromagnetic wave equation", "10", "4.1-4.2", (75, 80)),
        Unit("poynting", "Poynting vector and radiation pressure", "11", "4.3", (80, 84)),
        Unit("waves_conductors", "Waves in conductors and plasmas", "11", "4.4-4.5", (84, 89)),
        Unit("polarization_media", "Polarization and waves in media", "12", "4.6-4.7", (90, 95)),
        Unit("guided_waves", "Beyond the notes: guided waves", "", "", (0, 0)),
    ],
)

COURSES: dict[str, Course] = {c.topic: c for c in [EM1]}


def subject_of(topic: str) -> str:
    return COURSES[topic].subject if topic in COURSES else "mathematics"


def topic_title(topic: str) -> str:
    return COURSES[topic].title if topic in COURSES else topic.replace("_", " ").title()
