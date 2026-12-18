# Shruti Enterprises — Render demonstration deployment

This package is based on your latest uploaded project. It retains the current Corporate Engineering website, saved logo and company settings, and Website Studio V4. Your pre-existing enquiry database and Windows virtual environment have been deliberately excluded. The app creates a fresh empty database when needed.

## Quickest deployment (recommended)

1. Extract this ZIP. The project files are at the ZIP root.
2. Create a **private GitHub repository**, for example `shruti-enterprises`. Do not upload the original ZIP, Windows virtual environment, existing customer database, `data/` folder, passwords, or authentication tokens.
3. In GitHub, choose **Add file > Upload files** and upload the files from this extracted package. Ensure `app.py`, `render.yaml`, `requirements.txt`, `index.html`, `admin.html`, and `config.json` are at the repository root and commit them.
4. Sign in to https://dashboard.render.com using your GitHub account. Choose **New > Blueprint** and connect your repository. Render reads `render.yaml`.
5. When prompted for `ADMIN_PASSWORD`, enter a new, strong, private password. Render generates the `SECRET_KEY` automatically from the Blueprint.
6. Confirm that the service plan is **Free**, then deploy. Wait until the service status is Live.
7. Open the exact HTTPS URL displayed by Render. The same URL followed by `/admin` opens the password-protected admin panel. Share the public link with the owner; share the temporary password through a separate secure channel.

The Render URL is assigned during deployment, so do not assume a specific subdomain.

## Manual deployment if you prefer a Web Service

Select **New > Web Service**, connect the repository, select Python and Free plan, enter:

- Build command: `pip install -r requirements.txt`
- Start command: `gunicorn --bind 0.0.0.0:$PORT --workers 1 --threads 4 --timeout 60 app:app`
- Health check path: `/healthz`

Add these environment variables in Render (not in GitHub):
- `ADMIN_PASSWORD`: a new strong password of your choice.
- `SECRET_KEY`: a long random string, e.g. generate one with `python -c "import secrets; print(secrets.token_hex(32))"`.
- `HTTPS`: `1`
- `DEMO_MODE`: `1`
- `PYTHON_VERSION`: `3.12.12` (optional; matches the Blueprint).

Do not reuse passwords exposed in chat or screenshots. After editing environment variables, deploy/restart the service.

## Test with the owner

- Verify public page, logo, photos, and responsive layout.
- Open admin, sign in, edit a harmless headline and publish. Refresh public site.
- Submit an enquiry containing **dummy information and a sample drawing**, then review it in the admin panel and change status.
- Use Sign out when finished.
- Avoid sharing the demo link publicly. WhatsApp opens the configured phone number; it is still user-initiated.
- Confirm that the temporary email, phone, address and logo are appropriate for public display (the saved values from your project were intentionally preserved).

## Free service limitations

This is a **demonstration**, not production hosting. Free Render web services can sleep or restart. The local config, database and uploaded drawings may disappear on restart or redeployment. This package seeds the latest saved configuration from `config.json`; any changes made after deployment are runtime changes and may reset. The demo mode limits enquiries, disables SMTP, marks the RFQ form and admin as temporary, and discourages search indexing. Do not enter confidential customer information or real engineering files.

Individual element size controls remain preview-only, as in the supplied V4 admin. Branding, copy, theme, sections, services and gallery are saved through the existing configuration endpoint.

## Later production deployment

Before accepting real enquiries:
- Upgrade to a paid Render web service and attach a persistent disk, for example at `/var/data`. Set `DATA_DIR=/var/data`; only files under that path are persistent.
- Back up or securely migrate any demo data you intend to retain before switching the mount path. Start with clean demo data otherwise.
- Set `DEMO_MODE=0` and configure real owner contact details, a privacy notice, backups, stronger managed rate limiting/CAPTCHA and malware scanning for uploads. Do not rely on the lightweight application throttle as complete abuse protection.
- Configure email delivery. Render free web services block SMTP ports 25/465/587. The existing SMTP SSL integration is optional and requires valid credentials and an allowed port (e.g. 465 on a paid service); test it. An email API is an alternative, but is not implemented in this package.
- Keep `SECRET_KEY` stable and private and share admin access only with authorized people.
- Confirm owner approval, company facts, image rights, and all contact details before official launch.

## Local testing (Windows PowerShell)

```powershell
pip install -r requirements.txt
$env:ADMIN_PASSWORD="your-choice-of-a-strong-private-password"
python app.py
```

Open `http://127.0.0.1:8000/` and `http://127.0.0.1:8000/admin`. The updated backend explicitly reads UTF-8 and shows a clear login error if the password is not configured. The local server is intentionally not exposed to the internet.

## Validation performed

Flask test-client checks passed for homepage, health check, saved logo and settings, unauthenticated access rejection, successful and failed password login, actual admin template rendering, CSRF rejection, saving settings, sample drawing upload, enquiry fetch, status update, authenticated file download, and logout. Both public and admin JavaScript syntax checks passed. Cloud account deployment, real browser testing, Gunicorn on Render, and live email delivery have not yet been tested.

Official reference: https://render.com/docs/deploy-flask
Blueprint reference: https://render.com/docs/infrastructure-as-code
Free plan limits: https://render.com/docs/free
