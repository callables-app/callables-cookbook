# Teachable

Your [Teachable](https://teachable.com) school, live and read only: your courses, who's enrolled in each with their progress, and one student's courses.

It's part of the [Teachable to MailerLite](../../recipes/teachable_mailerlite/) recipe, which puts every student in a MailerLite group per course.

| Callable | What it does |
|---|---|
| **Courses** | Every course, with its id. Tick **Published only** to hide drafts |
| **Students in a course** | Everyone enrolled in a course: email, name, when they enrolled, percent complete, when they finished and when the enrollment expires. Untick **Active only** to include ended enrollments |
| **Find a student** | One student's courses by email: active or not, progress and completion |

`teachable_api.py` is the client, with no callables in it, so recipes import it: `from providers.teachable.teachable_api import Teachable`. It talks to `https://developers.teachable.com/v1` with the key in an `apiKey` header, pages lists 100 at a time, keeps under the school's limit of 100 requests a minute, and retries a 429.

## Set it up

1. As the school owner, open **Settings > API** in Teachable and create an API key. The public API needs a Teachable plan that includes it.
2. In the project's secrets, set `TEACHABLE_API_KEY`.

## Run locally

Put `TEACHABLE_API_KEY` in `.env` at the top of the repo, then:

    pip install callables -r requirements.txt
    call teachable courses
    call teachable find_student --email jane@example.com
