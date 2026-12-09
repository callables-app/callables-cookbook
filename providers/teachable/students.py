"""Teachable: your courses, who's enrolled in each, and one student's record. Read only."""
from callables import Group

from providers.teachable.teachable_api import SECRETS, Teachable, enrollment_is_active

teachable = Group("teachable", title="Teachable",
                  description="Your Teachable school, live: courses, who's enrolled in each, and one student's "
                              "courses and progress.",
                  secrets=SECRETS)


@teachable.deploy(title="Courses")
def courses(published_only: bool = False) -> list[dict]:
    """Every course in your school, with its id."""
    return [{"course": c.get("name"), "published": c.get("is_published"), "heading": c.get("heading"),
             "course_id": c["id"]} for c in Teachable().courses(published_only)]


@teachable.deploy(title="Students in a course", timeout=900)
def course_students(course_id: int, active_only: bool = True) -> list[dict]:
    """Everyone enrolled in one course, with their progress. Course id is in Courses."""
    api = Teachable()
    people = {u["id"]: u for u in api.users()}
    rows = []
    for e in api.enrollments(course_id):
        active = enrollment_is_active(e)
        if active_only and not active:
            continue
        u = people.get(e.get("user_id")) or {}
        rows.append({"email": u.get("email"), "name": u.get("name"), "enrolled": (e.get("enrolled_at") or "")[:10],
                     "percent_complete": e.get("percent_complete"), "completed": (e.get("completed_at") or "")[:10],
                     "expires": (e.get("expires_at") or "")[:10], "active": active, "user_id": e.get("user_id")})
    return rows


@teachable.deploy(title="Find a student")
def find_student(email: str) -> list[dict]:
    """One student's courses: enrolled, active, progress and completion."""
    user = Teachable().user_by_email(email)
    if not user:
        raise ValueError(f"No Teachable user with the email {email.strip()!r}.")
    return [{"course": c.get("course_name"), "active": c.get("is_active_enrollment"),
             "percent_complete": c.get("percent_complete"), "enrolled": (c.get("enrolled_at") or "")[:10],
             "completed": (c.get("completed_at") or "")[:10], "course_id": c.get("course_id"),
             "name": user.get("name"), "user_id": user.get("id")} for c in user.get("courses") or []]
