# RecallDSA frontend

The frontend is a React single-page app served by Vite. Run `npm run dev` from
this directory for local development and `npm run build` for a production build.

## Progressive web app

Production builds include a web app manifest and register `public/sw.js` after
the page loads. The service worker caches the app shell and static build assets
so the interface can reopen offline; API data and authenticated requests still
require a network connection. Installability and service-worker behavior
require HTTPS in production (localhost is supported for development).

## Python problem editor

The problem workspace at `/problems/<problem-id>/code` uses Monaco and sends
execution requests to the authenticated Django API. Django must be configured
with an isolated Judge0-compatible service; user code is never executed by the
Django process. Set these variables in `backend/.env` (keep provider secrets
out of the frontend):

```text
JUDGE0_API_URL=https://your-judge0-host
JUDGE0_API_KEY=your-provider-key
JUDGE0_API_HOST=your-rapidapi-host
```

`JUDGE0_API_KEY` and `JUDGE0_API_HOST` are optional for a self-hosted service.
Use a trusted HTTPS Judge0 deployment; the backend caps CPU time, wall time,
and memory and disables network access for submissions.

After applying backend migrations, seed the existing catalog's Python
signatures and test cases:

```powershell
cd ..\backend
python manage.py migrate
python manage.py seed_problem_execution
python manage.py runserver
```

The seeding command is safe to rerun. Newly added problems remain unavailable
for submission until an administrator adds a Python template, at least two
visible sample cases, and one hidden case in Django admin. Hidden input and
expected output are not included in editor or submission responses.
