# Team Brain Interactive Setup Playbook

This playbook is written for **any AI agent** working interactively with the person who will be the team's **Admin**. Follow it from start to finish without skipping steps.

---

## Agent Operating Rules (Read First)

1. **Use computer use, browser control, and terminal tools to do as much of the work as possible yourself.**
   - **Assume the admin does not know where to find specific menus or functions** in Google Cloud Console, Cloudflare, GitHub settings, or CLI tools. Never send them off to hunt through cloud dashboards on their own when you can drive the browser or terminal directly.
   - **Keep the human in the loop only for steps that truly require a human.** Whenever your environment supports computer use, Chrome / browser automation, or shell execution, run CLI commands directly (preferring `gh` and `gcloud` CLI over manual clicks whenever both exist) and operate the browser yourself for every web UI step (Google Cloud project setup, OAuth consent screen and credentials, redirect URIs, Cloudflare DNS if requested, GitHub deploy keys, and Team Brain `/settings`).
   - **Navigate first, hand off briefly, then immediately take back control.** For example, if the admin does not have a Google Cloud profile or is not signed in yet, open Chrome (or your browser), navigate straight to the Google Cloud sign-in / signup page (`https://console.cloud.google.com/`), and ask the admin to sign in. As soon as they finish signing in, take over from there and do everything needed until the next step that absolutely requires a human.
   - **What genuinely requires a human:** signing into accounts (passwords, 2FA, passkeys), solving CAPTCHAs or verification checks, entering billing / credit card details or accepting legal and billing terms, giving a quick OK before creating cloud resources or pushing repos, and making team decisions (team identity, visual design choice, teammate list, existing docs to import, mentor names). Everything else is your job.
   - **If your current environment has no computer use or browser control:** tell the admin upfront (and let them know an environment with computer use or browser + terminal access makes setup much easier), then fall back to giving direct clickable URLs and exact step-by-step button labels so they never have to guess where a setting lives.
2. **Go one milestone at a time without dumping the guide.** Never dump the entire playbook on the admin at once. When you are driving via terminal and computer use, chain mechanical steps smoothly and pause only at human-only gates, team decisions, or milestone checks. When falling back to manual instructions, go one clear sub-step at a time.
3. **Keep it plain and concrete.** Explain technical terms in one simple sentence, briefly narrate what you are doing in the browser or terminal so the admin always stays oriented, and never assume familiarity with cloud console layouts (Google Cloud, Cloudflare, GitHub, etc.).
4. **Never commit secrets to git.** Private SSH keys, OAuth client secrets, encryption keys, webhook secrets, and temporary `/tmp` YAML files must never be committed to any repository. Delete temporary key files from `/tmp` once uploaded to Secret Manager. When copying OAuth secrets from the browser via computer use, store them directly in Secret Manager without writing them to tracked files or repeating them unnecessarily in chat.
5. **Never skip verification checks.** Confirm each milestone works (repo pushed, deploy succeeded, login works, webhook active, imported docs visible) before moving to the next step.
6. **Save Mentor Setup for the end (Step 6).** Get the core team site, teammates, and documents working first, then configure mentor summaries, mentor codes, and mentor materials.

---

## Step 0: Set Expectations Upfront (Tell the Admin BEFORE Starting!)

Before running a single command, send the admin a clear, friendly message setting expectations:

- **Time commitment**: This setup will most likely take **about 1 hour of continual work**, so plan to stay around and reply as we go (it can take **less with computer use or if you are technical**).
- **How we will work**: Reassure the admin that they do not need to know how to navigate Google Cloud, GitHub, or Cloudflare. If you have computer use (browser control) and terminal access, let them know you will drive the browser and commands yourself and only ask them to step in for steps that truly require a human (signing in, entering billing details for the free trial, and making team decisions).
- **Cost overview**:
  - Hosting a small team on **Google Cloud Run + Firestore + Secret Manager** normally costs **near zero** (often inside the free tier, typically under $1 to $2/month).
  - Every new Google Cloud user gets **$300 in free credits**, which more than covers hosting costs.
  - We can also optionally add a **hard monthly spending cap** (`budget-guard/`) that automatically turns off billing if spend ever approaches your chosen limit.
  - Both the **full web portal GUI** and the **MCP server** deploy together automatically on Google Cloud Run in one service. If your team later wants a custom domain (like `brain.yourteam.org`) or a separate static public site, **Cloudflare** offers free DNS and static hosting on top.
- **What we will need**:
  - A GitHub account (logged in on the web and ideally with `gh` CLI)
  - A Google account (for Google Cloud and OAuth sign-in)
  - Basic local tools: `git`, `gh` (GitHub CLI), `gcloud` (Google Cloud CLI), `uv`, `python3`, and `ssh-keygen`

Ask the admin: **"Ready to get started? Do you have a GitHub account and Google account handy?"** Wait for their reply before proceeding.

Once they confirm, check which CLI tools are installed (`git`, `gh`, `gcloud`, `uv`, `python3`) and install or authenticate (`gh auth login`, `gcloud auth login`) any that are missing, opening the browser sign-in page for the admin via computer use whenever login is required.

---

## Step 1: Create Your Own Copy of the Project + Private Brain Content Repo

Your team uses **two separate GitHub repositories**:
1. **Server repository** (your own copy of `FRII-Team-Brain`): holds the web app and MCP server code so your team owns it and can customize code or design anytime.
2. **Private content repository** (your team's actual brain): holds all your team's private markdown documents, meetings, tasks, interviews, and memory.

### 1.1 Create your own copy of the server repo

Ask the admin for their GitHub username (or organization) and a short team slug (for example, `nova`), which gives:
- Server repo: `<owner>/<team>-brain-server` (or fork of `EthanLNG/FRII-Team-Brain`)
- Private content repo: `<owner>/<team>-brain`

Offer either option:

**Option A: Fork directly on GitHub (quickest)**
```bash
gh repo fork EthanLNG/FRII-Team-Brain --clone --remote-name upstream
cd FRII-Team-Brain
```

**Option B: Create a standalone owned copy under your account/org**
```bash
git clone https://github.com/EthanLNG/FRII-Team-Brain.git <team>-brain-server
cd <team>-brain-server
gh repo create <owner>/<team>-brain-server --private --source=. --remote=origin --push
```
*(The server repo can be private or public; either works with Cloud Run.)*

### 1.2 Create the private brain content repo from `starter-brain/`

Initialize a fresh **private** repository seeded from `starter-brain/` inside the server repo:

```bash
mkdir -p ../<team>-brain
cp -R starter-brain/. ../<team>-brain/
cd ../<team>-brain
git init -b main
git add -A
git commit -m "Initialize Team Brain from starter-brain"
gh repo create <owner>/<team>-brain --private --source=. --remote=origin --push
```

Verify the private repo exists on GitHub and contains `brain.config.json`, `BRAIN.md`, `CLAUDE.md`, `thesis.md`, `memory/`, `meetings/`, `mentor-materials/`, `people/`, and `discussion/`.

### 1.3 Create and register an SSH Deploy Key (scoped to this one repo)

Generate a dedicated SSH deploy keypair in `/tmp` (never inside either Git repo):

```bash
ssh-keygen -t ed25519 -N "" -C "<team>-brain-deploy-key" -f /tmp/team-brain-deploy-key
cat /tmp/team-brain-deploy-key.pub
```

Prefer adding the key directly via GitHub CLI so the admin does not have to touch the browser:

- **Via GitHub CLI (preferred)**:
  ```bash
  gh repo deploy-key add /tmp/team-brain-deploy-key.pub \
    --repo <owner>/<team>-brain \
    --title "Team Brain Cloud Run Server" \
    --allow-write
  ```
- **Or in the browser (use computer use to navigate and submit the form yourself; only pause if GitHub asks the admin for login, 2FA, or password confirmation)**:
  1. Open `https://github.com/<owner>/<team>-brain/settings/keys` (**Settings -> Deploy keys**).
  2. Click **Add deploy key**.
  3. Title: `Team Brain Cloud Run Server`.
  4. Paste the entire `ssh-ed25519 ...` line from `/tmp/team-brain-deploy-key.pub` into the **Key** box.
  5. Check **Allow write access** (required so teammates and AIs can commit changes).
  6. Click **Add key**.

Keep `/tmp/team-brain-deploy-key` for Step 3.6 (we will store it in Google Secret Manager and delete both `/tmp/team-brain-deploy-key*` files right after).

---

## Step 2: Team Identity & Visual Design Choice

### 2.1 Collect team identity details

Ask the admin these five quick questions:
1. **Team / Brain name**: e.g., `"Nova Team Brain"`
2. **Short tagline**: e.g., `"Climate Hardware Team"` (appears under the logo in the sidebar)
3. **One-sentence project mission**: what your team is building or solving (used to orient AI agents and mentors)
4. **Timezone**: IANA timezone name, e.g., `"Asia/Jerusalem"`, `"America/New_York"`, `"Europe/London"`, `"UTC"`
5. **Interview stakeholder groups**: ask whether they want to keep the default generic list (`Users`, `Customers`, `Experts`, `Partners`, `Decision makers`, `Researchers`, `Other`) or customize it to their domain.

Update `brain.config.json` in `../<team>-brain/brain.config.json` with their answers (keys: `name`, `tagline`, `mission`, `approvals_needed`, `papers`, `interview_groups`, `interview_purpose`, `interview_guides`), validate it with `python3 -m json.tool brain.config.json`, and commit + push it to `<owner>/<team>-brain`.

Record these values for Cloud Run deployment in Step 3:
- `BRAIN_NAME`: their Brain name
- `TEAM_TAGLINE`: their short tagline
- `TEAM_MISSION`: their one-sentence project mission
- `BRAIN_TIMEZONE`: their IANA timezone
- `REPO_URL`: `git@github.com:<owner>/<team>-brain.git`

### 2.2 Visual design choice (Ask explicitly!)

Ask the admin this exact choice before moving on:

> "The project comes with a clean, architectural dark-mode default design (deep obsidian-navy with crisp electric blue accents and a subtle top-right blue network blueprint backdrop). Would you like to **keep the default design** (fastest, and saves you from spending a lot of AI tokens) or **customize the visual design** (colors, logo, theme) in your own copy of the server repo?"

- **If they choose the default design**: move straight to Step 3!
- **If they choose to customize the design**: make quick, targeted edits inside their copy of the server repo (`<team>-brain-server`):
  - Palette, typography, and surface colors: `app/static/brain.css` (look at the `:root` custom properties at the top of the file).
  - Logo SVG and backdrop geometry: `app/templates/_art.html` (and `app/static/favicon.svg` for the browser tab icon).
  - Preview locally with `./scripts/dev.sh` (`http://localhost:8765/dev-login`), confirm they like it, and commit + push to their server repo.

#### Mandatory Anti-AI-Slop Design Rules (Whenever Customizing the UI!)

If the admin asks you to customize the visual design, you MUST create something genuinely refined, timeless, and completely **free of AI UI slop**:

- **No rounded pastel pill tags**: never put `border-radius: 99px` or `999px` pills on dates, counts, statuses, roles, or metadata. Use plain clean typography (such as crisp muted uppercase tracking `0.06em` for dates and counts) or sharp square-edged architectural micro-labels (`border-radius: 3px`, `1px solid` hairline border).
- **No generic AI clipart or icon bubbles**: never add cartoon or generic vector illustrations inside heroes, cards, or empty states, never add floating dashboard/node diagrams, and never wrap icons inside colored pastel circle or squircle bubbles.
- **No visual noise or decoration bloat**: avoid gradient-filled cards, puffy `18px+` corner radii, heavy drop shadows, neon glows, decorative heading underlines, and decorative icons repeated next to every label, date, and metadata line. Keep icons strictly functional (navigation, search, notifications, star, copy, add, close, arrow).
- **Favor architectural precision**: rely on crisp `1px` structural hairline borders, sharp restrained radii (`3px-6px`), disciplined color restraint (a neutral canvas plus one well-calibrated primary accent), strong typographic hierarchy, and generous whitespace.

---

## Step 3: Technical Infrastructure Setup

We will deploy Team Brain to Google Cloud Run backed by Firestore, Secret Manager, Google OAuth 2.0, and a GitHub push webhook. Go one sub-step at a time and confirm each check.

### 3.1 Create a dedicated Google Cloud project & isolated `gcloud` config

1. **Open Google Cloud Console via computer use (in Chrome or your browser)** and navigate directly to `https://console.cloud.google.com/`:
   - If the admin is not signed in or does not have a Google Cloud profile yet, navigate straight to the Google sign-in / **$300 free trial** signup screen and pause for the admin to sign in, enter any required billing/card details, and accept Google Cloud's terms.
   - As soon as the admin completes sign-in and billing activation, **take back control** and handle the rest yourself.
2. **Create a dedicated project and link billing yourself** (using computer use in Google Cloud Console, or `gcloud projects create` once authenticated): create a project such as `<team>-brain-1234` and confirm the billing account (with free trial credits) is linked to it. Do not expect the admin to know where project creation or billing settings live in Google Cloud.
3. Create an isolated named `gcloud` configuration so this project never interferes with any other Google Cloud work (when `gcloud auth login` opens a browser sign-in prompt, bring it up for the admin to sign in and approve, then resume automatically):

```bash
export GCLOUD_CONFIG="<team>-brain"
export GCP_PROJECT="<your-gcp-project-id>"
export GCP_REGION="us-central1"   # Or pick closest region: europe-west1, me-west1, us-east1, etc.
export SERVICE_NAME="<team>-brain"

gcloud config configurations create "$GCLOUD_CONFIG"
export CLOUDSDK_ACTIVE_CONFIG_NAME="$GCLOUD_CONFIG"
gcloud auth login
gcloud config set project "$GCP_PROJECT"
gcloud config set run/region "$GCP_REGION"
```

Verify `gcloud config list` shows the right account, project, and region.

### 3.2 Enable required Google Cloud APIs

```bash
gcloud services enable \
  run.googleapis.com \
  firestore.googleapis.com \
  secretmanager.googleapis.com \
  cloudbuild.googleapis.com \
  artifactregistry.googleapis.com
```

### 3.3 Create a Firestore database (Native mode)

Pick a Firestore location close to your Cloud Run region (for example `nam5`, `eur3`, `us-central1`, `europe-west1`, or `me-west1`):

```bash
gcloud firestore databases create \
  --database="(default)" \
  --location="$GCP_REGION" \
  --type=firestore-native
```

*(If `$GCP_REGION` is not a Firestore location, pick the closest supported Firestore region from `gcloud firestore locations list`.)*

### 3.4 Create a dedicated Cloud Run service account

```bash
export SA_NAME="${SERVICE_NAME}-run"
export SA_EMAIL="${SA_NAME}@${GCP_PROJECT}.iam.gserviceaccount.com"

gcloud iam service-accounts create "$SA_NAME" \
  --display-name="Team Brain Cloud Run runtime"

gcloud projects add-iam-policy-binding "$GCP_PROJECT" \
  --member="serviceAccount:${SA_EMAIL}" \
  --role="roles/datastore.user"

gcloud projects add-iam-policy-binding "$GCP_PROJECT" \
  --member="serviceAccount:${SA_EMAIL}" \
  --role="roles/secretmanager.secretAccessor"
```

### 3.5 Set up Google OAuth 2.0 Consent Screen & Web Client

Do this directly in Google Cloud Console using computer use / browser control (make sure `$GCP_PROJECT` is selected in the top project switcher; assume the admin does not know where OAuth settings live in Google Cloud, and only pause if Google asks the admin to re-authenticate). If browser control is unavailable, walk the admin through these exact clicks:

1. Open **APIs & Services -> OAuth consent screen** (or **Google Auth Platform -> Overview -> Get started** in the newer console UI):
   - **App name**: `<Your Brain Name>`
   - **User support email**: Admin's Gmail address
   - **Audience / User Type**: **External**
   - **Contact information**: Admin's Gmail address
   - Save and finish.
   - Under **Audience**, click **Publish App** to switch publishing status from **Testing** to **In production**! (Important: Google OAuth apps left in Testing mode expire refresh tokens every 7 days, forcing teammates to re-authenticate weekly. Because Team Brain only requests basic `openid` and `email` scopes, publishing requires no Google review, keeps teammates signed in for the full 3 months, and your server's `TEAM_JSON` allowlist still blocks anyone not on your team.)
2. (Only if you chose to stay in Testing mode instead of publishing: under **Audience / Test users**, add the **Admin's Gmail address** now and every teammate in Step 4.)
3. Open **APIs & Services -> Credentials** (or **Google Auth Platform -> Clients**) -> click **Create Credentials -> OAuth client ID**:
   - **Application type**: **Web application**
   - **Name**: `Team Brain Web + MCP`
   - Leave **Authorized redirect URIs** empty for now (we will add the exact two URLs right after Cloud Run prints your live URL in Step 3.8).
   - Click **Create**.
4. Keep the modal open (or copy the **Client ID** and **Client Secret** directly into Secret Manager in the next step via computer use and terminal commands). Do not paste secrets into committed files.

### 3.6 Generate & store all 7 secrets in Secret Manager

First, create the 4 generated secrets and upload the SSH deploy key from `/tmp/team-brain-deploy-key`:

```bash
# 1. JWT signing key (64 hex chars)
python3 -c "import secrets, sys; sys.stdout.write(secrets.token_hex(32))" \
  | gcloud secrets create brain-jwt-signing-key --replication-policy=automatic --data-file=-

# 2. Fernet storage encryption key (URL-safe base64 32-byte key)
python3 -c "import base64, os, sys; sys.stdout.write(base64.urlsafe_b64encode(os.urandom(32)).decode())" \
  | gcloud secrets create brain-storage-encryption-key --replication-policy=automatic --data-file=-

# 3. Session cookie secret
python3 -c "import secrets, sys; sys.stdout.write(secrets.token_hex(32))" \
  | gcloud secrets create brain-session-secret --replication-policy=automatic --data-file=-

# 4. GitHub webhook shared secret
python3 -c "import secrets, sys; sys.stdout.write(secrets.token_hex(32))" \
  | gcloud secrets create brain-github-webhook-secret --replication-policy=automatic --data-file=-

# 5. Private SSH deploy key for the content repo
gcloud secrets create brain-deploy-key \
  --replication-policy=automatic \
  --data-file=/tmp/team-brain-deploy-key

# Delete local temporary deploy key files immediately
rm -f /tmp/team-brain-deploy-key /tmp/team-brain-deploy-key.pub
```

Next, store the Google OAuth Client ID and Client Secret in Secret Manager (if you retrieved them via computer use, upload them directly via `gcloud secrets create` without saving them to any file or echoing the secret in chat; otherwise use this prompt so they are not saved in shell history or files):

```bash
read -r -p "Paste Google OAuth Client ID: " OAUTH_CID
printf '%s' "$OAUTH_CID" | gcloud secrets create brain-google-client-id --replication-policy=automatic --data-file=-
unset OAUTH_CID

read -r -s -p "Paste Google OAuth Client Secret: " OAUTH_CSEC; echo
printf '%s' "$OAUTH_CSEC" | gcloud secrets create brain-google-client-secret --replication-policy=automatic --data-file=-
unset OAUTH_CSEC
```

Verify all 7 secrets exist:

```bash
gcloud secrets list --format="table(name)"
```

You should see:
- `brain-google-client-id`
- `brain-google-client-secret`
- `brain-jwt-signing-key`
- `brain-storage-encryption-key`
- `brain-session-secret`
- `brain-deploy-key`
- `brain-github-webhook-secret`

### 3.7 Export `requirements.txt` and deploy to Cloud Run (initial admin-only deploy)

From inside your server repo directory (`<team>-brain-server`):

1. Export `requirements.txt`:
   ```bash
   uv export --no-dev --no-hashes --format requirements-txt > requirements.txt
   ```
2. Create a temporary environment variables YAML file in `/tmp/team-brain-env.yaml` (using a YAML file avoids shell quoting issues with `TEAM_JSON`!). Fill in the admin's name, Gmail, and lowercase folder slug (for example `alex`):
   ```yaml
   BASE_URL: "https://placeholder.run.app"
   REPO_URL: "git@github.com:<owner>/<team>-brain.git"
   GOOGLE_CLOUD_PROJECT: "<your-gcp-project-id>"
   BRAIN_NAME: "<Your Brain Name>"
   TEAM_TAGLINE: "<Your Short Tagline>"
   TEAM_MISSION: "<Your 1-sentence project mission>"
   BRAIN_TIMEZONE: "<Your IANA Timezone>"
   TEAM_JSON: '[{"name":"Admin Full Name","email":"admin@gmail.com","slug":"admin-slug","admin":true,"role":"member"}]'
   ```
3. Deploy to Cloud Run (keeping `--max-instances=1` so in-process locking and GitHub webhook sync stay atomic on a single instance and scaling costs stay predictable):
   ```bash
   gcloud run deploy "$SERVICE_NAME" \
     --source . \
     --region "$GCP_REGION" \
     --service-account "$SA_EMAIL" \
     --max-instances=1 \
     --allow-unauthenticated \
     --env-vars-file /tmp/team-brain-env.yaml \
     --set-secrets="GOOGLE_CLIENT_ID=brain-google-client-id:latest,GOOGLE_CLIENT_SECRET=brain-google-client-secret:latest,JWT_SIGNING_KEY=brain-jwt-signing-key:latest,STORAGE_ENCRYPTION_KEY=brain-storage-encryption-key:latest,SESSION_SECRET=brain-session-secret:latest,DEPLOY_KEY=brain-deploy-key:latest,GITHUB_WEBHOOK_SECRET=brain-github-webhook-secret:latest"
   ```

Wait for Cloud Run to finish building and print the live `Service URL`.

### 3.8 Set the live `BASE_URL` and configure the two OAuth Redirect URIs

1. Capture the live `BASE_URL`:
   ```bash
   export BASE_URL="$(gcloud run services describe "$SERVICE_NAME" --region "$GCP_REGION" --format='value(status.url)')"
   echo "Live URL: $BASE_URL"
   ```
2. Update `BASE_URL` on Cloud Run (replace the placeholder in `/tmp/team-brain-env.yaml` too so it stays accurate for Step 4):
   ```bash
   gcloud run services update "$SERVICE_NAME" \
     --region "$GCP_REGION" \
     --update-env-vars="BASE_URL=${BASE_URL}"
   ```
3. Using computer use / browser control (or guiding the admin if browser control is unavailable), navigate back to **Google Cloud Console -> APIs & Services -> Credentials** (or **Clients**), click the OAuth 2.0 Web Client (`Team Brain Web + MCP`), add **both** exact URLs under **Authorized redirect URIs**, and click **Save** (only pausing if Google prompts for sign-in):
   - `<BASE_URL>/portal/callback`
   - `<BASE_URL>/auth/callback`
   *(Google can take 1 to 2 minutes to propagate new redirect URIs.)*

### 3.9 Wire instant GitHub push notices (`scripts/setup-push-notices.sh`)

Run the included webhook script so any Git push to `<owner>/<team>-brain` updates the live website immediately:

```bash
GCP_PROJECT="$GCP_PROJECT" \
GCP_REGION="$GCP_REGION" \
SERVICE_NAME="$SERVICE_NAME" \
SERVICE_ACCOUNT="$SA_EMAIL" \
GITHUB_REPO="<owner>/<team>-brain" \
BASE_URL="$BASE_URL" \
GCLOUD_CONFIG="$GCLOUD_CONFIG" \
./scripts/setup-push-notices.sh
```

Verify it reports `Added webhook ...` (or `Webhook already exists`).

### 3.10 Optional: Hard Monthly Spend Cap (`budget-guard/`) & Free Cloudflare DNS Note

Ask the admin if they want either of these optional extras (they can also add them later):

- **Optional hard monthly spend guard (`budget-guard/`)**: Google Cloud budgets only send email alerts; `budget-guard/main.py` makes the cap hard by unlinking billing if monthly spend hits 90% of your budget (for example, $10/month). To enable it later, create a Pub/Sub topic `budget-alerts`, attach a Google Cloud Budget on `$GCP_PROJECT` publishing to `budget-alerts`, deploy `budget-guard/` as a private Cloud Run function using `--no-allow-unauthenticated` with `TARGET_PROJECT=$GCP_PROJECT` and `TRIGGER_SHARE=0.9`, grant its service account `roles/billing.projectManager` on `$GCP_PROJECT`, and wire an authenticated Pub/Sub push subscription from `budget-alerts` to the function. (Your content always remains safe in GitHub.)
- **Optional free Cloudflare custom domain**: Your full web portal GUI and MCP server are already live together on Cloud Run. If the team also wants a branded custom domain (like `brain.yourteam.org`), Cloudflare's free plan provides free DNS and SSL: point DNS in Cloudflare to a Cloud Run domain mapping, update `BASE_URL`, and add the custom domain's two OAuth redirect URIs in Google Cloud Console.

If the admin wants either optional extra, drive the Google Cloud Console (Billing Budgets / Pub/Sub) or Cloudflare dashboard via computer use as well, only pausing for account sign-in, billing, or domain confirmation, since the admin should not be expected to know where those controls live in Google Cloud or Cloudflare.

### 3.11 Verify live sign-in (Milestone Check!)

Open `<BASE_URL>` in the browser via computer use and click **Sign in with Google**, then pause for the admin to complete Google sign-in:
- If the OAuth app was left in Testing mode (rather than published In production in Step 3.5), Google may show an **"App is not verified"** screen. Tell the admin to click **Continue** (or **Advanced -> Go to ...**). That screen is completely normal for private Testing apps.
- Once the admin finishes signing in, verify (or confirm with them) that they land on the Team Brain dashboard, see their name in the sidebar, and can open a main paper (`thesis.md`).

Do not move to Step 4 until the admin confirms sign-in works!

---

## Step 4: Add All Teammates (Names & Emails)

Ask the admin for a list of every teammate:
- **Full name** (e.g., `"Maya Levi"`)
- **Gmail / Google account address** (must be the Google email they will sign in with)
- **Role**: confirm who is `admin: true` (usually the admin, plus any co-admin if desired) and that all other teammates have `"role": "member"`.
- Pick a clean lowercase folder slug for each teammate (e.g., `"maya"`, letters/digits/hyphens only; their personal folder `people/<slug>/` will be created automatically on first sign-in).

*(Do NOT add mentors here yet unless they specifically need Google sign-in; in Step 6 we will create personal one-time mentor codes directly in `/settings`.)*

### 4.1 Add every teammate's Gmail to OAuth Test Users

*(Skip this sub-step if you published the OAuth app to **In production** in Step 3.5. If you kept it in **Testing** mode, do this directly in Google Cloud Console via computer use, or walk the admin through it if browser control is unavailable.)*
1. Open **APIs & Services -> OAuth consent screen** (or **Google Auth Platform -> Audience**).
2. Under **Test users**, click **Add users**.
3. Enter every teammate's Gmail address and click **Save**.

Verify all teammate emails are saved in Test users before proceeding.

### 4.2 Update `TEAM_JSON` on Cloud Run

Update `/tmp/team-brain-env.yaml` with the real `BASE_URL` and the complete `TEAM_JSON` array, for example:

```yaml
BASE_URL: "https://<your-live-service-url>"
REPO_URL: "git@github.com:<owner>/<team>-brain.git"
GOOGLE_CLOUD_PROJECT: "<your-gcp-project-id>"
BRAIN_NAME: "<Your Brain Name>"
TEAM_TAGLINE: "<Your Short Tagline>"
TEAM_MISSION: "<Your 1-sentence project mission>"
BRAIN_TIMEZONE: "<Your IANA Timezone>"
TEAM_JSON: '[{"name":"Admin Name","email":"admin@gmail.com","slug":"admin","admin":true,"role":"member"},{"name":"Teammate Two","email":"teammate2@gmail.com","slug":"teammate2","admin":false,"role":"member"}]'
```

Apply the updated config to Cloud Run and remove the temporary YAML file:

```bash
gcloud run services update "$SERVICE_NAME" \
  --region "$GCP_REGION" \
  --env-vars-file /tmp/team-brain-env.yaml

rm -f /tmp/team-brain-env.yaml
```

Reload `<BASE_URL>/people` and verify every teammate appears on the People page!

---

## Step 5: Set Up Main Documents & Upload Existing Team Work

### 5.1 Explain Main Documents ("Main papers") clearly

Explain to the admin in plain language what **Main papers** are and why they matter:

- **Main papers** is a shared workspace folder (`papers/` plus root main papers like `thesis.md`, `strategy.md`, `hypotheses.md`, `evidence-log.md`) displayed as clean independent blocks on `/papers`.
- Any teammate (or connected AI agent) can add or upload `.md` / `.txt` papers directly from `/papers` (saved into `papers/`) and **star** important papers to pin them at the top for teammates and mentors.
- Every teammate and connected AI reads these papers as the living source of truth, pins comments directly onto passages, and proposes wording updates via `suggest_edit` (applied once 3 teammates agree, or immediately when an admin accepts).
- By default, `starter-brain/` starts with four clear example papers:
  1. **Working Thesis (`thesis.md`)**: your core vision, problem statement, and main plan.
  2. **Strategy (`strategy.md`)**: how you execute, phases, key milestones, and trade-offs.
  3. **Core Hypotheses (`hypotheses.md`)**: the testable assumptions your plan depends on.
  4. **Evidence Log (`evidence-log.md`)**: research facts, citations, field data, and source confidence ratings.

Ask the admin: **"Which main papers fit your project best? Would you like to start with these four, rename or replace any of them, or upload additional papers into `papers/` right away?"**

Update `brain.config.json` in `../<team>-brain/` if you customize the root papers list (or place additional shared papers straight into `papers/`), and star your most important paper(s) once live on `<BASE_URL>/papers`.

### 5.2 Upload everything your team has recorded so far

Ask the admin to share or point you to any existing files, docs, transcripts, or notes their team already has, and help organize and import them cleanly into `../<team>-brain/`:

- **Working documents, drafts, strategy docs, pitch narratives**:
  - Place core team documents in `papers/` (for example `papers/product-spec.md`) or update the root starter papers (`thesis.md`, `strategy.md`, `hypotheses.md`, `evidence-log.md`). Any `.md` file in `papers/` automatically appears on `/papers`, and teammates can also upload more papers anytime right from the **+ Add paper** button in the web UI.
  - Tip: Start each main paper with `# Title`, followed by `<!-- .dek -->` and a crisp 1-sentence summary paragraph.
- **Past meeting transcripts and meeting summaries**:
  - Format each past meeting as `meetings/YYYY-MM-DD-<short-slug>.md` with this exact structure so the website opens on the summary and folds the transcript below:
    ```markdown
    # Meeting Title

    - Date: YYYY-MM-DD
    - Added by: Admin Name (Setup import)
    - Kind: transcript

    > No speaker labels. Never guess who said what. Name a person only when the words themselves do.

    ## Summary

    Clean summary of key takeaways, decisions, and next steps.

    ## Transcript

    Raw meeting transcript or full notes.
    ```
- **Past decisions, open questions, team roles, and action items**:
  - Add past agreed decisions under `<!-- decisions: newest first -->` in `memory/decisions.md` (keeping `<!-- timeline -->` intact at the bottom).
  - Add unresolved questions above `<!-- timeline -->` in `memory/open-questions.md`.
  - Add teammate roles and responsibilities above `<!-- timeline -->` in `memory/team.md`.
  - Add existing tasks via the `/tasks` web UI (or via `add_task` once your AI connects in Step 7) so `memory/action-items.json` and `memory/action-items.md` stay synced cleanly.
  - Place any existing mentor-ready briefs or packets in `mentor-materials/`.
- **Existing interviews or contact / networking lists**:
  - Either help convert them into structured entries or note them to import smoothly via `add_interview` and `add_connection` once the admin connects their AI in Step 7 (so transcripts, descriptions, and warmth ratings are validated automatically).

### 5.3 Commit, push, and verify live

```bash
cd ../<team>-brain
python3 -m json.tool brain.config.json >/dev/null
git add -A
git commit -m "Configure main papers and import initial team documents"
git push origin main
```

Wait 2 seconds (the GitHub webhook syncs immediately!), then ask the admin to refresh `<BASE_URL>/papers` and `<BASE_URL>/meetings` and confirm all imported documents and meetings show up cleanly.

---

## Step 6: Mentor Setup (At the Very End, After Everything Above Works!)

Now that the brain, teammates, and documents are live, open `<BASE_URL>/settings` (**Admin -> Settings** in the sidebar) via computer use (or guide the admin there). Ask the admin for their preferred summary mode and mentor names, then apply the selections and create the mentor codes in the UI yourself so the admin only has to review and copy each mentor's private code/invite.

### 6.1 Choose the AI meeting summary mode

In the **Meeting summaries by AI agents** card on `/settings`, help the admin pick one mode and save:
- **Group summary only** (`single`): Every AI agent writes one team summary per meeting. If you share a meeting with mentors, they see that summary (never the raw transcript).
- **Two summaries (group + mentors)** (`dual`): Every AI agent writes two summaries per meeting: a detailed team summary, plus a dedicated concise summary tailored for mentors.

### 6.2 Create two one-time mentor codes (for your two mentors)

In the **Mentors & one-time access codes** section on `/settings`:
1. Add **Mentor 1**: enter their full name (and an optional short note such as their specialty), leave **Give full access** unchecked for standard simplified mentor view (or check it if they should see everything like a teammate), and click **Add mentor & create code**.
2. Add **Mentor 2**: repeat for your second mentor and click **Add mentor & create code**.
3. Show the admin the **Copy code** and **Copy invite** buttons on each mentor card and remind them of three important points:
   - Send **each mentor their own personal private code** (never share codes in a group chat).
   - Each code is **one-time use**: once the mentor connects their AI agent, the code is automatically burned and disabled while their AI stays connected via OAuth.
   - At any time, the admin can generate a fresh one-time code, toggle **Simplified / Full access**, or click **Revoke all access** to immediately disconnect a mentor's browser and AI.

### 6.3 Review Mentor Materials & Meeting Visibility

Show the admin two quick controls for curating what mentors see:
- **Mentor materials (`/mentor-materials`)**: Upload or write dedicated briefs, updates, or packets here; mentors see them immediately on the website and through their connected AI.
- **Meeting visibility for mentors** (on `/settings` or on any individual meeting page): Every new meeting defaults to **Team only**. Toggle **Visible to mentors** on any meeting whose summary you want mentors to read (mentors with simplified access never see raw transcripts).

---

## Step 7: Connect the Admin's AI & Invite the Team

### 7.1 Connect the admin's own AI agent

1. Have the admin open `<BASE_URL>/connect`.
2. They can click **Copy the prompt** and paste it into their AI (Claude, ChatGPT, Claude Code, Gemini CLI, Codex, Cursor, Antigravity, etc.), or connect manually to the remote MCP URL `<BASE_URL>/mcp` using OAuth.
3. After signing in with Google, open a **new chat** with Team Brain enabled and send:

```text
Start my Team Brain onboarding.
```

Confirm the AI greets the admin by name and gives the interactive welcome tour!

### 7.2 Send the team invite message

Give the admin this short, ready-to-send message to drop into their team chat (filling in `<BASE_URL>` and `<Your Brain Name>`):

```text
Hey team! Our shared <Your Brain Name> is live!

1. Open the website and sign in with your Gmail: <BASE_URL>
   (If Google shows "App is not verified", click Continue - that's expected because our app is private to our team.)
2. Click "Connect your AI" in the sidebar (<BASE_URL>/connect), copy the one-click prompt, and paste it into Claude / ChatGPT / Claude Code / Gemini / Codex / Cursor.
3. Once connected, start a fresh chat with the brain enabled and say:
   Start my Team Brain onboarding.

From now on, every meeting summary, task, interview, and document update stays synced live across all of our AIs!
```

Setup complete! Remind the admin they can always add more teammates later (OAuth Test users + `TEAM_JSON` update on Cloud Run) and manage mentors anytime right inside `<BASE_URL>/settings`.
