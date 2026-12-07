"""A first visit to the brain, tailored to the signed-in person's role."""

from .config import Member

ONBOARDING_COMMAND = "Start my Team Brain onboarding."
ONBOARDING_PROMPT = (
    "Start the Team Brain onboarding in this new chat. Call brief_me with show_intro=true "
    "(and call brain_rules if available). Greet me by my signed-in name and follow the returned "
    "onboarding.present_to_user guide: deliver a short, fun, energetic tour of the workspace's "
    "superpowers (for teammates, skip explaining the project itself because we already know it!), "
    "and invite me to try one right now. Follow the brain's rules from then on."
)

_DEFAULT_PAPERS = [
    "thesis.md",
    "strategy.md",
    "hypotheses.md",
    "evidence-log.md",
    "interview-methods.md",
]


def introduction(
    member: Member,
    base_url: str,
    *,
    brand_name: str = "Team Brain",
    main_papers: list[str] | None = None,
) -> dict:
    first_name = member.name.split()[0]
    brand = (brand_name or "").strip() or "Team Brain"
    paper_list = list(main_papers) if main_papers else list(_DEFAULT_PAPERS)
    first_paper = paper_list[0] if paper_list else "thesis.md"
    restricted = getattr(member, "restricted_mentor", member.mentor)
    if restricted:
        features = [
            {
                "feature": "Read the main papers",
                "example": f"Explain {brand}'s core plan and how the main papers fit together.",
                "tools": ["fetch"],
                "pages": paper_list,
            },
            {
                "feature": "Read Mentor materials",
                "example": "What briefs, notes, or files has the team shared in Mentor materials?",
                "tools": ["brief_me", "list_pages", "fetch"],
                "pages": ["mentor-materials/"],
            },
            {
                "feature": "Find an answer in the papers, Mentor materials, and shared summaries",
                "example": "Find what the main papers and Mentor materials say about our key assumptions.",
                "tools": ["search", "fetch", "list_pages"],
            },
            {
                "feature": "Catch up on shared meeting summaries",
                "example": "Which meeting summaries have been shared with mentors, and what are the main takeaways?",
                "tools": ["brief_me", "list_pages", "fetch"],
                "pages": ["meetings/"],
            },
            {
                "feature": "Comment on main papers, Mentor materials, and shared meeting summaries",
                "example": "Read this passage with me, then help me leave a comment or reply for the team.",
                "tools": ["list_comments", "comment", "reply"],
            },
            {
                "feature": "Browse interviews and networking connections",
                "example": "What did we learn from our recent interviews? Who can introduce us to key decision makers?",
                "tools": ["list_interviews", "list_connections", "get_person"],
            },
        ]
        return {
            "greeting": f"Hi {first_name}, welcome to {brand}!",
            "name": member.name,
            "role": member.role,
            "purpose": (
                "The team's main papers, Mentor materials, shared meeting summaries, interviews and networking connections, "
                "available through your own AI."
            ),
            "website": base_url,
            "start_with": first_paper,
            "features": features,
            "your_space": None,
            "working_together": (
                "As a mentor, you can read and comment on the main papers, Mentor materials, and shared meeting summaries, "
                "and browse interviews and networking connections. You cannot edit pages, suggest edits, "
                "or see internal team discussions, tasks, team memory, or raw transcripts; "
                "the team handles edits, votes, and decisions."
            ),
            "present_to_user": (
                "Give this introduction now without waiting for a request or asking whether to give a tour. "
                "Use the greeting and the person's name, in the language they are using. "
                f"Fetch {first_paper} (or the first available main paper from this briefing) before explaining the current plan, "
                "check list_pages('mentor-materials') or this briefing's mentor_materials list for briefs and files shared "
                "in Mentor materials, and check list_pages('meetings') or this briefing's shared_meetings list for any shared "
                "meeting summaries. "
                "Summarize the plan, any Mentor materials, and recent shared meeting summaries using the actual sources. "
                "Briefly explain what they can do with their connected AI (read main papers with fetch, "
                "browse and read Mentor materials with list_pages('mentor-materials') and fetch, "
                "list shared meeting summaries with list_pages('meetings'), search allowed pages with search, "
                "browse interviews and networking with list_interviews, list_connections, and get_person, and "
                "leave comments or replies on main papers, Mentor materials, and shared meeting summaries), with a few example "
                "requests and a link to the website. "
                "Explain their mentor role and what is visible to them. End by inviting them to choose a useful next step. "
                "This tour is an explanation, not permission to execute the example requests."
            ),
        }

    features = [
        {
            "feature": "Meeting summaries on autopilot",
            "summary": (
                "Paste a meeting transcript and your AI saves the summary, updates the Tasks board "
                "and to-do list, records decisions, syncs the new context to every teammate's AI agent "
                "right away, and can automatically suggest changes to the main papers based on what was discussed."
            ),
            "example": (
                "Here's today's meeting transcript. Save the summary, update our Tasks board with the "
                "action items, and suggest any edits to the main papers we agreed on."
            ),
            "tools": ["add_meeting_notes", "add_task", "update_task", "suggest_edit", "record_decision"],
            "pages": ["meetings/", "memory/decisions.md"],
        },
        {
            "feature": "Papers and comments straight from your agent",
            "summary": (
                "Thinking about changing something in a paper? Do it completely from chat: your AI reads "
                "the passage with everyone's existing comments already in view, pins comments directly on "
                "the text, and proposes exact edits (applied once enough teammates agree, or when the admin accepts)."
            ),
            "example": (
                f"Show open comments on {first_paper}, then help me suggest a sharper version of a key passage."
            ),
            "tools": ["fetch", "comment", "suggest_edit", "list_comments", "review_comment"],
            "pages": paper_list,
        },
        {
            "feature": "Interviews and network as a queryable AI database",
            "summary": (
                "Had a great interview where they offered 3 relevant introductions? Don't write it down "
                "manually: drop the transcript in chat and your AI logs the interview and connections "
                "(checking gaps with you first). Later, query your whole network like a database, and once "
                "you have tens or hundreds of interviews, run your agent across all of them to synthesize "
                "patterns and deeper insights."
            ),
            "example": (
                "Who in our network can introduce us to key decision makers, and what patterns keep "
                "coming up across our interviews so far?"
            ),
            "tools": [
                "add_interview",
                "list_interviews",
                "add_connection",
                "list_connections",
                "get_person",
                "describe_person",
            ],
        },
        {
            "feature": "Tasks, live team sync, and mentor materials straight from chat (web UI optional)",
            "summary": (
                "Manage the Tasks board, search across every page in the workspace, catch up on recent team "
                "activity, draft freely in your personal scratchpad, and share docs with mentors in "
                "mentor-materials/, all synchronized across every teammate's AI agent directly from chat."
            ),
            "example": (
                "Show my open tasks and what changed since yesterday, or save this draft in my folder."
            ),
            "tools": [
                "list_tasks",
                "add_task",
                "update_task",
                "search",
                "whats_new",
                "brief_me",
                "list_pages",
                "write_page",
            ],
            "pages": [f"people/{member.slug}/", "mentor-materials/"],
        },
    ]
    try_first = [
        'Drop a meeting transcript here and say: "Summarize this, update our Tasks board, and suggest any paper edits we discussed."',
        f'Ask: "Show open comments on {first_paper}, or help me propose an exact edit to a passage right from chat."',
        'Ask: "Who in our network can introduce us to someone useful, and what insights stand out across our interviews?"',
        'Ask: "What changed since yesterday, and what is on my Tasks board right now?"',
    ]
    return {
        "greeting": f"Hi {first_name}, welcome to {brand}!",
        "name": member.name,
        "role": member.role,
        "purpose": (
            f"One synchronized {brand} workspace shared across every teammate's AI agent: live access to the main papers, "
            "comments, interviews, network, tasks, and meeting summaries. You can run almost everything "
            "straight from your AI chat without even needing to open the web interface, so the team moves at light speed."
        ),
        "website": base_url,
        "features": features,
        "try_first": try_first,
        "your_space": f"people/{member.slug}/",
        "working_together": (
            "Everything saved here syncs live across every teammate's AI agent. Your personal folder "
            f"(people/{member.slug}/) is yours to write and edit freely. On shared project documents, "
            "use comment or suggest_edit (changes apply once enough teammates agree, or when the admin accepts); "
            "AI ideas stay proposals until the team accepts them."
        ),
        "present_to_user": (
            "Give this welcome tour right now without waiting for a request or asking whether to give a tour. "
            "Use the greeting and the person's first name, in the language they are using, and call brain_rules "
            "once if you haven't yet. "
            f"IMPORTANT: Do NOT fetch or summarize {first_paper} and do NOT pitch or explain their own project back "
            "to them (they already know their project; only summarize it if they ask). "
            "Keep the tour short, fun, punchy, and easy to scan (tight bullets, high energy, no wall of text): "
            f"1. Open with the core superpower: from now on, every teammate's AI agent shares one synchronized "
            f"live {brand} (main papers, comments, interviews, network, tasks, and meeting summaries), and they "
            "theoretically don't even have to open the web interface because almost everything works straight from chat. "
            "2. Show off the 4 superpowers in this exact order: "
            "(a) Meeting summaries on autopilot: paste a meeting transcript and you save the summary, automatically "
            "update the Tasks board and to-do list, sync the new context to every teammate's AI immediately, and "
            "can propose edits to the main papers from what was discussed; "
            "(b) Papers and comments straight from chat: read passages with teammates' comments already visible, "
            "pin comments directly on the text, and propose exact edits with suggest_edit (applied once enough teammates "
            "agree or the admin accepts); "
            "(c) Interviews and network as a queryable AI database: drop an interview transcript to log the "
            "interview and offered introductions automatically (checking gaps with them), query the network like "
            "a database, and synthesize patterns across tens or hundreds of interviews; "
            "(d) Tasks, live team sync, and mentor materials straight from chat (web UI optional): tasks, full-text "
            f"search, recent team activity, their personal scratchpad (people/{member.slug}/), and sharing docs in "
            "mentor-materials/. "
            "Include a quick link to the website for when they want to browse visually. "
            "End with a fun invitation to test one right now using 3 or 4 concrete prompts from try_first. "
            "This tour is an explanation only, not permission to execute the example requests yet."
        ),
    }
