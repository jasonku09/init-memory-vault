# init-memory-vault

A [Claude Code](https://claude.com/claude-code) skill that scaffolds a beginner-friendly Obsidian vault, giving Claude persistent, portable memory across conversations.

> **Your AI memory, in plain markdown you own.** Not locked in a provider's database. Read it, edit it, sync it across devices. If Claude gets retired tomorrow, the files come with you to whatever model is next.

## What it does

Sets up a minimal, flat vault structure — no PARA, no buckets, no ingestion folders. Just the files Claude needs to know who you are at the start of every session:

```
<vault>/
├── CLAUDE.md
├── index.md              # auto-regenerated dashboard (always-loaded context)
├── About me.md           # who you are
├── Working preferences.md # how you want Claude to work
├── Mission.md            # 3-year goal
├── projects/             # one folder per active project
├── people/               # thinkers/heroes (optional)
├── notes/                # free-form sandbox
├── Daily/
└── Attachments/
```

The skill then wires the vault into `~/.claude/CLAUDE.md` so `index.md` is loaded at the start of **every** Claude Code session, regardless of project. A nightly LaunchAgent sync regenerates `index.md`'s top context block from your memory-source files.

## Two seeding paths

1. **Extract from an existing chatbot** — paste a prompt into ChatGPT or Claude.ai; the response seeds most of the vault automatically.
2. **5-question interview** — guided Q&A (~3 minutes).

Both paths land in the same files. Then an optional Step 6 adds deeper context: values, thinkers/heroes, frameworks.

## Installation

Drop the skill into your user-global Claude Code skills directory:

```bash
git clone https://github.com/jasonku09/init-memory-vault.git ~/.claude/skills/init-memory-vault
```

Restart Claude Code. Then trigger it by typing:

```
/init-memory-vault
```

…or by asking Claude to "set up memory for Claude Code" / "scaffold a portable AI memory vault" / "give Claude long-term memory."

## Requirements

- Claude Code (CLI, desktop, or IDE extension)
- macOS (the nightly sync uses `launchd`; on Linux/Windows you'll need to wire your own cron)
- Optional: [Obsidian](https://obsidian.md) to browse the vault (any markdown editor works)

## How it differs from `init-obsidian-vault`

This skill is deliberately minimal — just the memory layer.

If you want PARA folders, a Karpathy-style wiki, and a raw-content ingestion workflow, use [`init-obsidian-vault`](https://github.com/jasonku09/init-obsidian-vault) instead. The two are mutually compatible — run each in a different directory if you want both.

## Layout

- `SKILL.md` — skill manifest with frontmatter and the full procedure Claude follows.
- `references/` — templates Claude renders into the vault (`CLAUDE.md`, `index.md`, `About me.md`, etc.) and the interview / extraction-prompt scripts.
- `scripts/` — the nightly sync (`sync-memory-vault.py`) and its `launchd` plist template.

## License

MIT
