<p align="center"><img src="docs/images/logo.svg" width="72" height="72" alt="Team Brain logo: a brain whose threads branch out from one shared core"></p>

# FRII Team Brain

An open-source, self-hosted **Team Brain** web portal and MCP server backed by a private GitHub repository, so every teammate's AI agent (Claude, ChatGPT, Claude Code, Codex, Cursor, Antigravity, or any remote MCP + OAuth client) shares one synchronized live knowledge bank.

Your team gets canonical main papers with inline comments and edit proposals, meeting summaries on autopilot, a shared Tasks board, a queryable Interviews & Networking database, personal workspaces, and a dedicated Mentor portal with one-time OAuth codes and Mentor Materials.

![The dashboard: a greeting with the team's mission, workspace counts, the latest meetings and open tasks, and a living network of neurons spreading from the top right corner](docs/images/dashboard.png)

<table>
  <tr>
    <td width="50%"><img src="docs/images/papers.png" alt="Main papers: the team's core documents as cards, each with its reading time and last update"></td>
    <td width="50%"><img src="docs/images/tasks.png" alt="The Tasks board: To do, In progress and Done columns with each task's owners and due date"></td>
  </tr>
  <tr>
    <td align="center"><sub>Main papers</sub></td>
    <td align="center"><sub>Tasks board</sub></td>
  </tr>
</table>

<sub>Screenshots show a demo team with sample data. The brain's name, tagline and mission come from each team's own settings.</sub>

> [!IMPORTANT]
> **AI Agents:** Read [SETUP.md](SETUP.md) before doing anything else. Handle as much of the setup as possible yourself using terminal commands and computer use (browser / Chrome automation), only bringing the admin into the loop for steps that truly require a human (such as signing in, billing details, or team decisions).

## Quick Start for Team Admins

Copy and paste this short prompt directly into your AI agent (Claude, ChatGPT, Claude Code, Codex, Cursor, or Antigravity):

```text
Set up Team Brain for my team using https://github.com/EthanLNG/FRII-Team-Brain. Read SETUP.md in the repo first and handle as much of the setup as possible yourself using computer use (browser automation) and terminal commands, only pausing for me when a step truly requires a human (like signing in, billing, or team decisions).
```

Your AI agent will drive as much of the setup as possible (using terminal tools and computer use when available) and only pause when your input is genuinely needed: creating your own copy of the project and a private brain repository, deploying to Google Cloud Run, adding your teammates, importing your existing documents and meetings, and creating mentor access codes. Plan for about 1 hour of setup time (often less with computer use or if you are technical).

## What Your Team Gets

- **One live brain across every AI agent**: Every teammate connects their own AI over MCP (`/mcp`) using Google OAuth. Every edit, comment, task, and meeting note is saved as a signed Git commit in your private GitHub content repository.
- **Main papers, comments & edit proposals**: Define your team's canonical documents (such as Working Thesis, Strategy, Core Hypotheses, and Evidence Log) in `brain.config.json`. Read them in a clean full-screen layout, pin comments on exact passages, and propose wording changes with `suggest_edit` (applied once 3 teammates agree, or immediately when an admin accepts).
- **Meeting summaries on autopilot**: Paste a meeting transcript into chat or the web form. Your AI saves a clean summary with the raw transcript folded below, updates the Tasks board, logs decisions, and proposes updates to affected papers. Admins can choose single group summaries or dual summaries (team + mentors).
- **Tasks board (`/tasks`)**: Shared To do, In progress, and Done board with per-person checklists for multi-person and `@everyone` tasks, synced automatically into `memory/action-items.md`.
- **Interviews & Networking database (`/interviews`, `/connections`)**: Drop an interview transcript into chat and your AI extracts structured summaries, insights, interviewees, warmth ratings, and introduction pipelines so your whole team can query its network like a database.
- **Dedicated Mentor portal (`/settings`, `/mentor-materials`)**: Generate personal one-time mentor sign-in codes right in Admin Settings (codes burn automatically once the mentor connects their AI via OAuth). Share dedicated briefs in `mentor-materials/`, toggle individual meeting summaries visible to mentors (never raw transcripts), or grant Full Access to a mentor with one click.
- **Personal folders, notifications & fast search**: Every teammate gets a personal `people/<slug>/` folder, a personalized notification bell (`/notifications`) for `@mentions`, replies, and tasks, and instant keyword search supporting English and Hebrew.

## Architecture

- **Server**: Python 3.12, [FastMCP](https://gofastmcp.com) (`/mcp`), Starlette (`/`), Jinja2 templates, and vanilla JS & CSS (no frontend build pipeline).
- **Content Repository**: Your own **private GitHub repository** (seeded from [`starter-brain/`](starter-brain/)), accessed via a repo-scoped SSH deploy key and updated immediately via GitHub push webhooks (`/github/push`).
- **Cloud Hosting & Security**: Google Cloud Run (scales to zero when idle), Google Firestore (encrypted OAuth records, mentor codes, and per-person state), Google Secret Manager, and Google OAuth 2.0.

| Path | Purpose |
|---|---|
| [`SETUP.md`](SETUP.md) | Complete interactive setup playbook for AI agents and team admins |
| [`starter-brain/`](starter-brain/) | Clean template files to initialize your team's private content repository |
| `app/` | FastMCP server, Starlette web portal, Git sync, comments, tasks, outreach, and mentor OAuth |
| `scripts/dev.sh` | One-command local development runner (auto-seeds a local bare repo from `starter-brain/`) |
| `scripts/setup-push-notices.sh` | Parameterized script to wire GitHub push webhooks to Cloud Run |
| `budget-guard/` | Optional Cloud Run function that hard-caps monthly Google Cloud spend |

## Cost Overview

- **Google Cloud hosting**: Running a small team on Cloud Run + Firestore + Secret Manager typically costs **near zero** (often inside the free tier, usually under $1 to $2/month).
- **Free trial credits**: Every new Google Cloud user receives **$300 in free credits**, which more than covers hosting costs.
- **Optional hard spend cap**: Deploy [`budget-guard/`](budget-guard/main.py) alongside a Google Cloud Budget to automatically unlink billing if spend ever reaches your threshold.
- **All-in-one Cloud Run hosting (web portal GUI + MCP included)**: Deploying to Google Cloud Run launches both the full team web portal GUI and the MCP server (`/mcp` and `/mentor/mcp`) together in one service. **Cloudflare** is strictly optional if you later want free DNS or a custom domain (like `brain.yourteam.org`) in front of your Cloud Run URL, or a separate static public site.

## Local Development

Install dependencies with [uv](https://docs.astral.sh/uv/) and run the local dev server:

```bash
uv sync
./scripts/dev.sh
```

On first run, `scripts/dev.sh` automatically creates a temporary local bare Git repository seeded from `starter-brain/` (your real GitHub repo is never touched). Open `http://localhost:8765/dev-login` to explore as the default admin user, or pass `TEAM_JSON` to test multiple accounts via `/dev-login?as=<slug>`.

> [!WARNING]
> Dev mode disables authentication (`BRAIN_DEV_MODE=1`). Never deploy to production with `BRAIN_DEV_MODE=1`.

Run the test suite:

```bash
uv run pytest -q
```

## Configuration Summary

Runtime settings are passed to Cloud Run as environment variables and Secret Manager secrets, while team documents and identity live in your private content repo's `brain.config.json`:

- **Environment variables**: `BASE_URL`, `REPO_URL`, `TEAM_JSON`, `GOOGLE_CLOUD_PROJECT`, `BRAIN_NAME`, `TEAM_TAGLINE`, `TEAM_MISSION`, `BRAIN_TIMEZONE` (plus optional `APPROVALS_NEEDED`, `REPO_BRANCH`, and `FIRESTORE_DATABASE`).
- **Secret Manager secrets**: `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `JWT_SIGNING_KEY`, `STORAGE_ENCRYPTION_KEY` (Fernet key), `SESSION_SECRET`, `DEPLOY_KEY`, and `GITHUB_WEBHOOK_SECRET`.

See [SETUP.md](SETUP.md) for exact step-by-step instructions to generate, store, and deploy everything.

## License

Released under the [MIT License](LICENSE).
