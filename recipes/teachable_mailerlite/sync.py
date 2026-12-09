"""Teachable to MailerLite: every student in a MailerLite group per course, and an alumni group for those who finish.

Teachable's own MailerLite integration only sends new events from the day you turn it on, and only adds people to a
group. This syncs the whole school, then keeps it in step every day:

- Each course gets a MailerLite group named "<prefix><course name>" ("Course: Python 101" by default), made on the
  first live run. Everyone with an active enrollment who hasn't finished the course is in it.
- Finishing a course moves the student to the alumni group ("Alumni" by default) and, unless you turn it off, out of
  the course's group.
- When an enrollment ends (a cancelled subscription, a refund, an expired enrollment, an unenrollment), the student
  is taken out of that course's group. They stay a MailerLite subscriber, and in any other groups.
- Anyone who unsubscribed, bounced or was marked junk in MailerLite is skipped. They're never resubscribed or added to
  a group.

The runs are idempotent: someone already in the right groups costs no MailerLite request, so a daily run only does
the changes, and a backfill that hits the time limit picks up where it stopped when you run it again.
"""
from dataclasses import dataclass, field

from callables import Group, alert, progress

from providers.mailerlite.mailerlite_api import OPTED_OUT
from providers.mailerlite.mailerlite_api import SECRETS as MAILERLITE_SECRETS
from providers.mailerlite.mailerlite_api import MailerLite, MailerLiteError
from providers.teachable.teachable_api import SECRETS as TEACHABLE_SECRETS
from providers.teachable.teachable_api import Teachable, TeachableError, enrollment_is_active

sync = Group("teachable_mailerlite", title="Teachable to MailerLite",
             description="Teachable students in MailerLite: a group per course, an alumni group for those who finish, "
                         "and out of a course's group when the enrollment ends. Opt-outs are respected.",
             secrets=TEACHABLE_SECRETS + MAILERLITE_SECRETS)

PREFIX = "Course: "
ALUMNI = "Alumni"
STEPS = ["Read Teachable", "Read MailerLite", "Update MailerLite"]


@dataclass
class Student:
    email: str
    name: str = ""
    active: set = field(default_factory=set)      # course ids with an active enrollment
    completed: set = field(default_factory=set)   # course ids finished (active or not)


def split_name(name: str | None) -> dict:
    """MailerLite's default fields: name (first) and last_name."""
    parts = (name or "").strip().split(None, 1)
    out = {}
    if parts:
        out["name"] = parts[0]
    if len(parts) > 1:
        out["last_name"] = parts[1]
    return out


def group_names(courses: list[dict], prefix: str) -> dict[int, str]:
    """course id -> MailerLite group name. Two courses with the same name get their ids added."""
    names: dict[int, str] = {}
    seen: dict[str, int] = {}
    for c in courses:
        base = f"{prefix}{(c.get('name') or f'Course {c['id']}').strip()}"
        seen[base] = seen.get(base, 0) + 1
    for c in courses:
        base = f"{prefix}{(c.get('name') or f'Course {c['id']}').strip()}"
        names[c["id"]] = (f"{base} ({c['id']})" if seen[base] > 1 else base)[:255]
    return names


def wanted_groups(student: Student, course_groups: dict[int, str], alumni: str, move_completed: bool) -> set[str]:
    """The MailerLite groups this student belongs in, out of the ones this sync manages."""
    want = set()
    for course_id in student.active:
        if course_id in course_groups and not (move_completed and alumni and course_id in student.completed):
            want.add(course_groups[course_id])
    if alumni and any(c in course_groups for c in student.completed):
        want.add(alumni)
    return want


def plan(students: dict[str, Student], course_groups: dict[int, str], members: dict[str, dict[str, str]],
         opted_out: dict[str, str], alumni: str, move_completed: bool, remove_ended: bool,
         removable: set[str] | None = None) -> list[dict]:
    """The changes that bring MailerLite in line with Teachable. Pure, so it can be tested without either API.

    students: email -> Student. members: group name -> {email: subscriber id} (active and unconfirmed members).
    opted_out: email -> MailerLite status, for subscribers who unsubscribed, bounced or were marked junk.
    removable: the groups people may be taken out of (default: every course group in course_groups).
    Returns rows {email, name, action, group}: action is "add", "remove" or "skip: <status>"."""
    rows: list[dict] = []
    want_by_group: dict[str, set[str]] = {}
    for email, s in sorted(students.items()):
        want = wanted_groups(s, course_groups, alumni, move_completed)
        for g in want:
            want_by_group.setdefault(g, set()).add(email)
        missing = sorted(g for g in want if email not in members.get(g, {}))
        if not missing:
            continue
        if email in opted_out:
            rows.append({"email": email, "name": s.name, "action": f"skip: {opted_out[email] or 'opted out'}",
                         "group": ", ".join(missing)})
            continue
        rows += [{"email": email, "name": s.name, "action": "add", "group": g} for g in missing]
    if remove_ended:
        for g in sorted(removable if removable is not None else set(course_groups.values())):
            for email in sorted(members.get(g, {})):
                if email not in want_by_group.get(g, set()):
                    name = students[email].name if email in students else ""
                    rows.append({"email": email, "name": name, "action": "remove", "group": g})
    return rows


def _courses_in_scope(all_courses: list[dict], only: str | None) -> list[dict]:
    if not only:
        return all_courses
    wanted = [w.strip().lower() for w in only.split(",") if w.strip()]
    picked = [c for c in all_courses if str(c["id"]) in wanted or (c.get("name") or "").strip().lower() in wanted]
    unknown = [w for w in wanted if not any(w in (str(c["id"]), (c.get("name") or "").strip().lower())
                                            for c in picked)]
    if unknown:
        raise ValueError(f"No Teachable course {', '.join(unknown)}. Use names or ids from Teachable > Courses.")
    return picked


def _read_teachable(api: Teachable, courses: list[dict]) -> dict[str, Student]:
    progress("Reading Teachable users")
    people = {u["id"]: u for u in api.users()}
    students: dict[str, Student] = {}
    for c in progress.iter(courses, "Reading enrollments", unit="courses"):
        for e in api.enrollments(c["id"]):
            u = people.get(e.get("user_id"))
            if not u or not u.get("email"):
                continue
            email = u["email"].strip().lower()
            s = students.setdefault(email, Student(email=email, name=u.get("name") or ""))
            if enrollment_is_active(e):
                s.active.add(c["id"])
            if e.get("completed_at"):
                s.completed.add(c["id"])
    return students


def _group_ids(ml: MailerLite, names: set[str], create: bool) -> tuple[dict[str, str | None], set[str]]:
    """(group name -> id, the names that didn't exist yet), for the groups the sync manages. Missing groups are
    made when `create`; otherwise their id is None."""
    existing = {g["name"]: g["id"] for g in ml.groups()}
    out, new = {}, set()
    for name in sorted(names):
        if name in existing:
            out[name] = existing[name]
        else:
            new.add(name)
            out[name] = ml.create_group(name)["id"] if create else None
    return out, new


def _members(ml: MailerLite, ids: dict[str, str | None], new: set[str]) -> dict[str, dict[str, str]]:
    """group name -> {email: subscriber id} of its active and unconfirmed members. New groups are empty."""
    return {name: ({(s.get("email") or "").lower(): s["id"] for s in ml.group_members(gid)}
                   if gid and name not in new else {})
            for name, gid in progress.iter(list(ids.items()), "Reading MailerLite groups", unit="groups")}


def _apply(ml: MailerLite, rows: list[dict], students: dict[str, Student], ids: dict[str, str],
           members: dict[str, dict[str, str]]) -> list[dict]:
    """Do the planned changes: one upsert per person for everything they're added to, one call per removal."""
    adds: dict[str, list[dict]] = {}
    for r in rows:
        if r["action"] == "add":
            adds.setdefault(r["email"], []).append(r)
    done: list[dict] = []
    for email, person_rows in progress.iter(list(adds.items()), "Adding students", unit="students"):
        s = students.get(email)
        try:
            ml.upsert(email, split_name(s.name if s else ""), [ids[r["group"]] for r in person_rows])
            done += [{**r, "result": "done"} for r in person_rows]
        except MailerLiteError as e:
            done += [{**r, "result": f"failed: {e}"} for r in person_rows]
    removals = [r for r in rows if r["action"] == "remove"]
    for r in progress.iter(removals, "Removing ended enrollments", unit="removals"):
        try:
            ml.unassign(members[r["group"]][r["email"]], ids[r["group"]])
            done.append({**r, "result": "done"})
        except MailerLiteError as e:
            done.append({**r, "result": f"failed: {e}"})
    done += [{**r, "result": "skipped"} for r in rows if r["action"].startswith("skip")]
    return done


def run_sync(dry_run: bool, courses: str | None, group_prefix: str, alumni_group: str, move_completed: bool,
             remove_ended: bool, published_only: bool) -> list[dict]:
    group_prefix = group_prefix if group_prefix is not None else PREFIX
    alumni_group = (alumni_group or "").strip()
    with progress.step("Read Teachable"):
        api = Teachable()
        scope = _courses_in_scope(api.courses(published_only), courses)
        course_groups = group_names(scope, group_prefix)
        students = _read_teachable(api, scope)
    with progress.step("Read MailerLite"):
        ml = MailerLite()
        managed = set(course_groups.values()) | ({alumni_group} if alumni_group else set())
        ids, new = _group_ids(ml, managed, create=not dry_run)
        members = _members(ml, ids, new)
        opted_out = {(s.get("email") or "").lower(): s.get("status") for s in ml.subscribers(",".join(OPTED_OUT))}
    rows = plan(students, course_groups, members, opted_out, alumni_group, move_completed, remove_ended)
    print(f"{len(students)} students in {len(scope)} courses; {len(opted_out)} opted out in MailerLite; "
          f"{sum(r['action'] == 'add' for r in rows)} adds, {sum(r['action'] == 'remove' for r in rows)} removals.")
    if dry_run:
        progress.skip("Update MailerLite", reason="dry run")
        return [{**r, "result": "preview" + (" (new group)" if r["group"] in new else "")} for r in rows] or \
            [{"email": "", "name": "", "action": "none", "group": "", "result": "Everything is already in sync."}]
    with progress.step("Update MailerLite"):
        done = _apply(ml, rows, students, ids, members)
    failed = [r for r in done if r["result"].startswith("failed")]
    if failed:
        alert(f"Teachable to MailerLite: {len(failed)} changes failed",
              detail="\n".join(f"{r['email']} {r['action']} {r['group']}: {r['result']}" for r in failed[:15]),
              level="warning", key="teachable-mailerlite-failed")
    return done or [{"email": "", "name": "", "action": "none", "group": "", "result": "Everything is already in sync."}]


@sync.deploy(title="Backfill all students", steps=STEPS, timeout=900)
def backfill(dry_run: bool = True, courses: str | None = None, group_prefix: str = PREFIX,
             alumni_group: str = ALUMNI, move_completed: bool = True, remove_ended: bool = False,
             published_only: bool = False) -> list[dict]:
    """Every student you already have into MailerLite: a group per course, plus alumni. Run once, dry run first.

    Courses limits it to some courses (names or ids, comma separated); empty is all of them. Remove ended takes
    people whose enrollment ended out of the course's group. Run it again if it stops at the time limit: it picks
    up where it left off.
    """
    return run_sync(dry_run, courses, group_prefix, alumni_group, move_completed, remove_ended, published_only)


# Every day at 06:00 UTC. Change or delete the line to move or stop it, or add your own schedule in the web app.
@sync.deploy(title="Daily sync", steps=STEPS, timeout=900, schedule="0 6 * * *")
def daily_sync(dry_run: bool = False, courses: str | None = None, group_prefix: str = PREFIX,
               alumni_group: str = ALUMNI, move_completed: bool = True, remove_ended: bool = True,
               published_only: bool = False) -> list[dict]:
    """New enrollments, completions and ended enrollments since the last run, applied to MailerLite."""
    return run_sync(dry_run, courses, group_prefix, alumni_group, move_completed, remove_ended, published_only)


@sync.deploy(title="Resync a student")
def resync_student(email: str, dry_run: bool = False, group_prefix: str = PREFIX, alumni_group: str = ALUMNI,
                   move_completed: bool = True, remove_ended: bool = True) -> list[dict]:
    """Put one student in the right MailerLite groups now, from their Teachable courses. For support."""
    alumni_group = (alumni_group or "").strip()
    user = Teachable().user_by_email(email)
    if not user:
        raise ValueError(f"No Teachable user with the email {email.strip()!r}. Check the address they signed up with.")
    address = (user.get("email") or email).strip().lower()
    their_courses = user.get("courses") or []
    course_groups = group_names([{"id": c["course_id"], "name": c.get("course_name")} for c in their_courses],
                                group_prefix)
    student = Student(email=address, name=user.get("name") or "")
    for c in their_courses:
        if enrollment_is_active(c):
            student.active.add(c["course_id"])
        if c.get("completed_at"):
            student.completed.add(c["course_id"])

    ml = MailerLite()
    sub = ml.subscriber(address)
    current = {g.get("name"): g["id"] for g in (sub or {}).get("groups") or []}
    managed = set(course_groups.values()) | ({alumni_group} if alumni_group else set())
    in_good_standing = sub is not None and sub.get("status") not in OPTED_OUT
    members = {g: ({address: sub["id"]} if g in current and in_good_standing else {}) for g in managed}
    opted_out = {address: sub.get("status")} if sub and sub.get("status") in OPTED_OUT else {}
    rows = plan({address: student}, course_groups, members, opted_out, alumni_group, move_completed, remove_ended)
    if dry_run:
        return [{**r, "result": "preview"} for r in rows] or \
            [{"email": address, "name": student.name, "action": "none", "group": "",
              "result": f"Already in sync ({sub.get('status') if sub else 'not in MailerLite'})."}]
    ids = {**current, **_group_ids(ml, {r["group"] for r in rows if r["action"] == "add"}, create=True)[0]}
    done = _apply(ml, rows, {address: student}, ids, members)
    return done or [{"email": address, "name": student.name, "action": "none", "group": "",
                     "result": f"Already in sync ({sub.get('status') if sub else 'not in MailerLite'})."}]
