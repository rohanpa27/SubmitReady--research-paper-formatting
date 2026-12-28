# Private online preview (repository stays private)

Runs the real app on Render's free web service. Only people with your secret link can open it.

1. Sign up at https://render.com with your GitHub account and allow access to this repository only.
2. New → Web Service → pick the repository, branch `claude/magical-dirac-dtwb2u`, language **Docker**, instance type **Free**.
3. Add environment variables:
   - `PREVIEW_KEY`: a long random string (a password manager can make one; letters and numbers, 30 or more)
   - `PRODUCTION`: `1`
   - `CLIENT_IP_HEADER`: `x-forwarded-for`
4. Deploy. Your link is `https://<service-name>.onrender.com/?key=<PREVIEW_KEY>`.

Anyone you forward that link to can get in. To revoke it, change `PREVIEW_KEY`.

Free-tier limits: the service sleeps after 15 minutes without visitors (about a minute to wake), and
accounts, added journals and uploads are erased whenever it restarts. Use test documents only.

Do not use `render.yaml` for this: it sets up the paid plan with a permanent disk, for launch.
