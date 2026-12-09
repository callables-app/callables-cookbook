# Teachable to MailerLite

Every Teachable student in MailerLite: a group per course, an alumni group for those who finish, and out of a course's group when their enrollment ends. Run the backfill once for the students you already have, then a daily sync keeps it in step. Support gets a form to resync one student.

Teachable's own MailerLite integration only sends new events from the day you turn it on, only students who opted in, and only adds people to a group. Existing students, per-course groups, moving students to alumni when they finish and taking them out when a subscription is cancelled are left to you. This recipe does those.

| Callable | What it does |
|---|---|
| **Backfill all students** | Every student you already have into MailerLite. A dry run by default: it lists every add and removal (and which groups are new) without changing anything |
| **Daily sync** | The same sync, live, every day at 06:00 UTC: new enrollments added, completions moved to alumni, ended enrollments removed |
| **Resync a student** | One student, by email, put in the right groups now from their Teachable record. For your support team |

## What it does to MailerLite

- **A group per course**, named `Course: <course name>` (change the prefix with **Group prefix**). It's made on the first live run. Two courses with the same name get the course id added.
- **In the course's group**: everyone with an active enrollment who hasn't finished.
- **Finished**: added to the `Alumni` group (change it with **Alumni group**, or leave it empty for no alumni group). With **Move completed** on, they also leave the course's group.
- **Enrollment ended** (cancelled subscription, refund, expiry, unenrolled): out of that course's group, with **Remove ended** on. It's on for the daily sync and the resync form, and off for the backfill so a first run only adds. They stay a subscriber and in every other group.
- **Opt-outs**: anyone who is unsubscribed, bounced or junk in MailerLite is skipped and shown as `skip: unsubscribed` (or bounced, junk). They are never resubscribed or added to a group.
- **New subscribers** get their first name and last name from the Teachable name (MailerLite's `name` and `last_name` fields). People already in MailerLite keep the name they have unless they're added to a group, when it's refreshed from Teachable.

Only groups named for a course in the run are ever emptied, and nobody is ever removed from the alumni group or any group of yours. **Courses** limits a run to some courses (names or ids, comma separated).

Runs are idempotent. Someone already in the right groups costs no MailerLite request, so the daily run only spends time on the changes. A backfill that hits the time limit (15 minutes) picks up where it stopped when you run it again.

## How it's built

    providers/teachable/teachable_api.py       the client: courses, users, course enrollments (apiKey header, page/per)
    providers/teachable/students.py            Teachable group: Courses, Students in a course, Find a student
    providers/mailerlite/mailerlite_api.py     the client: groups, group members, subscribers, upsert, assign/unassign
    providers/mailerlite/subscribers.py        MailerLite group: Groups, Find a subscriber
    recipes/teachable_mailerlite/sync.py       the sync: plan() works out the changes, _apply() makes them
    recipes/teachable_mailerlite/callables.toml  include: both provider folders, for Folder = recipes/teachable_mailerlite

A run reads, then plans, then writes:

1. **Teachable**: every course, every user (for emails and names), and each course's enrollments. An enrollment is active unless its `expires_at` has passed (the student record's `is_active_enrollment`, used by the resync form, wins when it's there). `completed_at` marks a finish.
2. **MailerLite**: the groups (made if missing on a live run), each managed group's active and unconfirmed members, and every unsubscribed, bounced and junk subscriber.
3. **plan()** compares them and lists the adds, removals and skips. A dry run returns that list.
4. Each person who needs groups gets one `POST /api/subscribers` with all of them (an upsert: it creates or updates the subscriber, and only ever adds groups). Each removal is a `DELETE /api/subscribers/{id}/groups/{group_id}`.

Both clients space out their requests to stay under the rate limits (Teachable's 100 a minute per school, MailerLite's 120 a minute) and wait and retry on a 429. If any change fails, the rest still run, the result shows `failed: …` on that row, and you get an alert.

## Set it up

1. **Teachable**: as the school owner, open **Settings > API** and create an API key. The public API needs a Teachable plan that includes it.
2. **MailerLite**: open **Integrations > MailerLite API** and generate a token.
3. **Deploy**: fork the cookbook, open **New project** in Callables, pick your fork and set **Folder** to `recipes/teachable_mailerlite`. Or deploy the whole cookbook with **Folder** empty.
4. In the project's secrets, set `TEACHABLE_API_KEY` and `MAILERLITE_API_KEY`.
5. Run **Backfill all students** with **Dry run** ticked and read the list. Untick it and run it again.
6. The **Daily sync** schedule is in the code (`schedule="0 6 * * *"`, UTC) and starts on deploy. To run it at another time, change that line, or delete it and add a schedule in the web app with your time zone.
7. Share **Resync a student** with your support team. They only need the student's email.

If you also use Teachable's built-in MailerLite integration, either turn it off or keep its group out of the `Course: ` names, so the two don't fight over the same group.

## Good to know

- Teachable's API doesn't say whether a student agreed to marketing email, so the sync can't read Teachable's opt-in. It respects MailerLite's: whoever unsubscribed there is left alone. Make sure your terms cover emailing students, or turn on double opt-in in MailerLite so new subscribers come in as unconfirmed until they confirm.
- Teachable's user list pages through the first 10,000 users. In a bigger school, students past that are skipped by the bulk runs, and the daily sync would take them out of their course groups, so untick **Remove ended** on its schedule. **Resync a student** still handles them.
- Groups are matched by name. If you rename a course in Teachable, the next live run makes a group with the new name; move or delete the old one in MailerLite.

## Run locally

Put `TEACHABLE_API_KEY` and `MAILERLITE_API_KEY` in `.env` at the top of the repo, then:

    pip install callables -r requirements.txt
    call check --root recipes/teachable_mailerlite
    call teachable_mailerlite backfill                    # dry run
    call teachable_mailerlite backfill --no-dry-run
    call teachable_mailerlite resync_student --email jane@example.com
