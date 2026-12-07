# Meetings

Team meeting summaries and transcripts live in this folder as `YYYY-MM-DD-<short-slug>.md`.

## How to add a meeting

Use `add_meeting_notes` from your AI agent or the **Add a meeting** button on the website. Each meeting page follows this structure:

```markdown
# Meeting Title

- Date: 2026-01-15
- Added by: Teammate Name (Claude)
- Kind: transcript

> No speaker labels. Never guess who said what. Name a person only when the words themselves do.

## Summary

Key takeaways, decisions, and next steps for the team.

## Mentor summary

Optional concise summary for mentors (included when dual summary mode is enabled in Admin Settings).

## Transcript

Full transcript or meeting notes (folded by default on the website).
```

## Visibility

New meetings are visible only to teammates by default. An admin can toggle visibility for mentors on any meeting page or in **Admin Settings** (`/settings`). Mentors with simplified access only see the summary (never raw transcripts).
