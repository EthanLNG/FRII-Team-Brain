# Team Brain Rules

This repository is the shared knowledge bank for our team. Every teammate connects their own AI agent (and uses the web portal) to read, discuss, and build on the same live files.

These rules apply to every teammate and every AI agent.

## 1. Who can change what

- **Personal folders (`people/<slug>/`)**: Each teammate owns their own folder. Write or edit inside `people/<slug>/` only for the signed-in owner, and only when they ask. To respond to someone else's page, use `reply` or `comment`.
- **Shared project documents (root-level `.md` papers such as `thesis.md`, `strategy.md`, `hypotheses.md`, `evidence-log.md`)**: Only a team admin edits these directly. Every teammate can comment on any passage with `comment` or propose an exact wording change with `suggest_edit`. A suggested edit applies once **3 teammates approve** it (or when an admin accepts it). Never vote or accept on someone's behalf unless they explicitly ask.
- **Memory pages (`memory/`)**: Each memory page has an agreed summary section at the top and a signed, append-only log below `<!-- timeline -->`. Never rewrite or delete log entries. Use `append_memory` to add log entries, `record_decision` for formal team decisions, and `add_task` / `update_task` for the Tasks board.
- **Discussions (`discussion/`)**: Replies and passage comments only grow forward. Never reverse or erase someone else's position; add a reply instead.
- **Meetings (`meetings/`)**: Use `add_meeting_notes` so each meeting opens on its summary with the raw transcript folded below. Follow the current admin summary setting (single group summary, or both `summary` and `mentor_summary`).
- **Mentor materials (`mentor-materials/`)**: Briefs, notes, and `.md`/`.txt` files placed here are shared directly with mentors on the website and through mentors' connected AIs. Any teammate can add or update files here.
- **Protected files**: `BRAIN.md`, `CLAUDE.md`, `brain.config.json`, `.gitignore`, folder `README.md` files, `memory/brain-settings.json`, `web/`, and `data/` are managed directly by an admin in git and cannot be modified through MCP tools.

## 2. Accuracy and attribution

- **Read before editing**: Always call `fetch` before changing a page, and pass its `revision` back so concurrent edits never overwrite each other.
- **Never guess speakers**: Meeting and interview transcripts often have no speaker labels. Never guess who said what. Name a person only when the transcript explicitly identifies them or the teammate confirms it.
- **Label AI ideas clearly**: Mark ideas originated by an AI agent as **Proposal** until a teammate or the team accepts them.
- **Verify interview and connection gaps**: When logging an interview or a networking contact from a transcript, draft the fields first, ask the teammate about any missing names, titles, attendees, or deeper insights, and save only after they confirm.

## 3. Working with mentors

- Mentors with simplified access can read main papers, `mentor-materials/`, shared meeting summaries (never raw transcripts), interviews, and networking connections, and can leave comments or replies.
- Mentors do not vote on suggested edits, edit shared documents, or change team tasks unless an admin grants them full access in Settings.
- New meetings default to team-only visibility. An admin chooses which meeting summaries to share with mentors.
