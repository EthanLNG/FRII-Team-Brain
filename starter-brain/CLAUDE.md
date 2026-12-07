# Team Brain Guide for AI Agents

Read `BRAIN.md` first for the core rules. This file maps the repository structure and working habits for all AI agents connected to this brain.

## Files

- `brain.config.json`: Team identity, main papers order and cover cards, and interview stakeholder groups.
- `BRAIN.md`: Canonical rules for who can edit what and how the team works together.
- `thesis.md`: Working thesis covering our mission, core problem, and main plan.
- `strategy.md`: Execution strategy, milestones, and how we go from plan to real-world impact.
- `hypotheses.md`: Core assumptions we are testing through research and interviews.
- `evidence-log.md`: Facts, sources, and confidence levels backing up our work.
- `memory/decisions.md`: Agreed team decisions (newest first) plus an append-only timeline.
- `memory/action-items.md` and `memory/action-items.json`: Live Tasks board synced into markdown.
- `memory/open-questions.md`: Unresolved questions the team is actively investigating.
- `memory/team.md`: Teammate roles, focus areas, and responsibilities.
- `memory/interviews.json` and `memory/connections.json`: Structured interviews and networking database (plus generated `.md` views).
- `meetings/`: Team meeting summaries and folded transcripts (`meetings/YYYY-MM-DD-slug.md`).
- `interviews/`: Full transcripts attached to logged interviews.
- `mentor-materials/`: Briefs, updates, and notes shared directly with mentors.
- `people/<slug>/`: Personal workspace for each teammate (private write access to its owner).
- `discussion/`: Passage comment files (`.comments.json`) and page reply threads.

## Working rules

1. Start every new working session by calling `brief_me` so you have the latest changes, open tasks, and team context.
2. When summarizing a meeting with `add_meeting_notes`, check the current summary mode from `brief_me` or `brain_rules`: write one `summary` in `single` mode, or both `summary` and `mentor_summary` in `dual` mode.
3. After saving a meeting, offer to carry its outcomes into the brain: add agreed tasks (`add_task`), update finished tasks (`update_task`), record formal decisions (`record_decision`), and propose updates to affected main papers (`suggest_edit` with `based_on` set to the meeting path).
4. Never fabricate facts, citations, or speaker attributions. If a transcript does not identify a speaker, write neutrally or ask the teammate to clarify.
5. Keep main papers concise and structured. Put detailed drafts and scratch notes inside `people/<slug>/` until they are ready to propose as edits.
6. When adding interviews or connections, show the drafted fields to the teammate, ask about every gap and deeper insight, and save only after confirmation.
7. Respect mentor boundaries: place mentor-facing briefs in `mentor-materials/` and never expose internal team-only notes or raw transcripts in mentor summaries.
