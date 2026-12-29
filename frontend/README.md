# RecallDSA frontend

The frontend is a React single-page app served by vite. Run `npm run dev` from
this directory for local development and `npm run build` for a production build.

## Progressive web app

Production builds include a web app manifest and register `public/sw.js` after
the page loads. The service worker caches the app shell and static build assets
so the interface can reopen offline; API data and authenticated requests still
require a network connection. Installability and service-worker behavior
require HTTPS in production (localhost is supported for development).

## Python problem editor

The problem workspace at `/problems/<problem-id>/code` uses Monaco and sends
execution requests to the authenticated Django API. Django forwards Python
source to OnlineCompiler.io's isolated sandbox; it never executes submissions
itself. Put the API key from the OnlineCompiler.io dashboard in
`backend/.env`:

```text
ONLINECOMPILER_API_KEY=your-api-key
```

Keep this key on the backend; never commit it or put it in frontend
environment variables. Restart Django after changing `backend/.env`. The
backend uses `python-3.14`, calls `/api/run-code-sync/` for custom input and
`/api/run-tests/` for sample runs and full submissions. Per-run limits can be
adjusted with `ONLINECOMPILER_TIME_LIMIT` and
`ONLINECOMPILER_MEMORY_LIMIT_MB`; server-side caps keep the configured values
within safe bounds.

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
