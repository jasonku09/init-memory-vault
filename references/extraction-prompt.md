# Extraction prompt

Paste this into the ChatGPT or Claude.ai conversation that has the most history about you. The model will use what it knows from prior conversations (and stored memory, if it has any) to produce a structured summary you can drop back into the scaffold flow.

If neither tool has long-term memory of you, this won't work well — fall back to the interview.

---

```
Based on what you know about me from our conversation history (and any memory you have stored), generate a structured summary of who I am. Use the format below exactly. Be specific — name actual people, projects, companies, deadlines. If you genuinely don't know something for a section, write "nothing known" — do not make things up.

## About me
- Name:
- Profession / role:
- Stage or situation (what's currently going on for me — career stage, life phase, geography if relevant):
- Anything else load-bearing about my identity:

## Mission
- 1–3 year goal (what I'm trying to build or become):
- The "why" behind it (the driving reason, if I've articulated one):

## Active projects
List 1–5 things I'm actively spending time on right now. For each: name + one-line description + current state or status if known.

## Working preferences
How do I want AI assistants to work with me? Tone (terse vs. verbose), conventions I've stated I care about, tools I prefer (e.g. "use ripgrep, not grep"), things that consistently annoy me. If I haven't explicitly stated preferences in our history, write "nothing known — user will fill in manually."

## Anything else
Constraints, quirks, context, or facts that don't fit above but that you'd want a new AI assistant to know about me before starting work.

---

Output as plain markdown. No commentary before or after — just the structured sections above.
```

---

After the chatbot returns its response, paste it back into the Claude Code conversation. The skill will parse the sections into the right files (`About me.md`, `Mission.md`, `Working preferences.md`, `projects/<Name>/README.md`).

If a section came back as "nothing known," the skill will follow up with the matching interview question — usually just one or two follow-ups, much shorter than the full interview.
