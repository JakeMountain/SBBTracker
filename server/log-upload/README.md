# Log upload server

Receives the game logs that SBBTracker users choose to share (Settings > Data). It's a Cloudflare Pages project
with Functions, and a D1 database that stores the gzip-compressed uploads. https://sbbtracker-logs.pages.dev

- `functions/api/v1/upload.js`: `POST` one gzip part (≤1.5 MB). It validates the headers and rate-limits per
  hashed IP. It also caps the total bytes per day, so a flood can't exhaust the free tier. Duplicate parts are
  ignored.
- `functions/api/v1/admin/`: lists, downloads and deletes uploads. Requests need `Authorization: Bearer <ADMIN_TOKEN>`.
- `schema.sql`: the `uploads` table.

The tracker side is `sbbtracker/log_sharing.py`. It replaces the game's session ticket and the account's PlayFab
id with a hash before anything is sent. `public/index.html` is the privacy notice that the tracker links to. Keep
it in step with what `log_sharing.py` sends (see `docs/data-sources.md`), and redeploy after changing it.

## Deploy
Needs a Cloudflare API token with Pages and D1 edit rights in `CLOUDFLARE_API_TOKEN` and `CLOUDFLARE_ACCOUNT_ID`.
```sh
npx wrangler d1 execute sbbtracker-logs --remote --file=schema.sql   # once, or after schema changes
npx wrangler pages deploy public --project-name sbbtracker-logs --branch main
```
Secrets are set once with `wrangler pages secret put`:
- `ADMIN_TOKEN`: the bearer token for the admin endpoints;
- `IP_SALT`: random, used for hashing IPs.

Never commit either.

## Download shared logs
`python tools/fetch_shared_logs.py <out dir>` (in the repo root) downloads new uploads. It reads the admin token
from the `SBBTRACKER_LOGS_TOKEN` environment variable.
