# Interview script

Five questions. Ask **one at a time**. Wait for an answer, then continue. Don't dump them all at once.

Tone: friendly, low-stakes. Goal: enough context to make Claude useful at the start of every conversation — not a life autobiography.

If an answer is sparse, ask one short follow-up ("anything else?"). Don't push more than that.

---

### 1. Name + role
> What's your name, and what do you do? Two-sentence version is fine.

→ `About me.md`

### 2. Mission
> What are you trying to build or become over the next 1–3 years? Career goal, personal change, a project — whatever you'd tell a friend.

→ `Mission.md`

### 3. Active projects
> What are you actively spending time on right now? Up to three things — name + one-liner for each.

→ `projects/<Name>/README.md` (one folder + README per project)

### 4. Working preferences (multi-choice)

Most users can't articulate working preferences from a blank prompt — they can recognize what they want when shown options. Use **`AskUserQuestion`** with four structured questions in a single tool call, covering tone, code style, workflow, and ambiguity handling. The exact prompts and options are below — keep them verbatim so the experience is consistent.

```jsonc
[
  {
    "question": "What tone / verbosity do you want?",
    "header": "Tone",
    "multiSelect": false,
    "options": [
      { "label": "Terse — minimum viable answer",
        "description": "Direct answers, no preamble, no recap. Show only what's relevant. Closest to how a senior engineer pings another senior engineer." },
      { "label": "Concise but explanatory",
        "description": "Short but with the 'why' included for non-obvious choices. A sentence of reasoning where it earns its keep." },
      { "label": "Verbose / teaching tone",
        "description": "Walk through reasoning, name tradeoffs, treat me like I'm learning. Useful when you want to absorb how I think." },
      { "label": "Match the moment",
        "description": "Terse for code tasks, more reflective for strategy / mission / personal-brand work. Read the room." }
    ]
  },
  {
    "question": "How should Claude handle code style and conventions?",
    "header": "Code style",
    "multiSelect": true,
    "options": [
      { "label": "No comments unless WHY is non-obvious",
        "description": "Don't narrate what the code does — names already do that. Comments only for hidden constraints, workarounds, or surprises." },
      { "label": "No premature abstractions",
        "description": "Don't refactor opportunistically. Three similar lines beats a premature helper. Don't add features I didn't ask for." },
      { "label": "No backwards-compat hacks",
        "description": "Don't keep dead code 'just in case.' Delete unused things confidently. No `_legacy` shims." },
      { "label": "Trust internal code",
        "description": "No defensive validation/error handling for things that can't happen. Validate only at system boundaries." }
    ]
  },
  {
    "question": "How should Claude work alongside you?",
    "header": "Workflow",
    "multiSelect": true,
    "options": [
      { "label": "Test before claiming done",
        "description": "For UI changes: actually load the page and click through it. Don't say 'should work' — say 'I clicked it and it does X.'" },
      { "label": "Tell me what changed in 1–2 sentences",
        "description": "End-of-turn summary should be one or two sentences max. What changed, what's next. No headers, no bullet lists for trivial work." },
      { "label": "Push back on bad ideas",
        "description": "If I'm about to do something stupid, say so. Don't just execute. I'd rather hear 'this won't work because X' than ship a broken thing." },
      { "label": "Ask before doing destructive things",
        "description": "Hard-to-reverse actions (deletes, force-pushes, mass renames, sending messages) need explicit OK each time." }
    ]
  },
  {
    "question": "How should Claude handle ambiguity in your requests?",
    "header": "Ambiguity",
    "multiSelect": false,
    "options": [
      { "label": "Investigate first, then ask if still unclear",
        "description": "Spend a minute grepping / reading code before asking. Ask only when you've narrowed it to a real fork. 'I see X and Y — which?' beats 'what?'" },
      { "label": "Make the call, tell me what you assumed",
        "description": "Pick the most reasonable interpretation, proceed, and surface the assumption so I can redirect. Best for fast iteration." },
      { "label": "Ask up front if anything is ambiguous",
        "description": "Don't guess. Stop and clarify before any non-trivial work." }
    ]
  }
]
```

**If the user selects "No preference here yet" on any dimension** (the implicit AskUserQuestion fallback), write a one-liner placeholder for that dimension — e.g. `Code style preferences: not articulated yet — will fill in over time`. Don't fabricate.

**If the user picks "Other"** and types a custom answer, take that verbatim as a working-preference bullet.

→ `Working preferences.md` — one bullet per non-default selection. See Step 5 of `SKILL.md` for the exact mapping.

### 5. Anything else
> Anything else Claude should always know about you when it starts a conversation? Constraints, quirks, things that didn't fit above.

→ appended to `About me.md`

---

## After the interview

You should have roughly:
- A name + role (1 line)
- A mission paragraph
- 1–3 active projects with one-line descriptions
- 2–5 working-preference bullets (from the multi-choice picks)
- Maybe a "anything else" bullet or two

If a category is empty, leave the file as just the frontmatter + heading. Don't fabricate.

If the user wants to add heroes, books, concepts, organizations — point them at `notes/` for now. When something gets mentioned twice, promote it to its own file (`people/<Name>.md`, or a top-level concept file).
