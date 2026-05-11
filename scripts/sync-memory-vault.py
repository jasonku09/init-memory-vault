#!/usr/bin/env python3
"""
sync-memory-vault.py

Nightly sync for a memory vault scaffolded by the init-memory-vault skill.

Does four things:
    1. For each (date, project) pair with at least one Claude Code session that day,
       generate <vault>/projects/<project>/<date>_status.md with two sections:
         - What you worked on (2–5 bullets from the transcript)
         - Recommended next steps (1–3 bullets the LLM derives)
       Today's file regenerates each run. Files for past dates are frozen.

    2. For any project whose README.md is still an auto-created stub (i.e. contains
       the "_(Auto-created by sync." marker), populate the README from the project's
       status files. Once a real description is in place — by user or by LLM — the
       README is never overwritten.

    3. Refresh <vault>/index.md's top context block (About / Mission / Currently active /
       Core principles / Working preferences) via claude -p, drawing from `About me.md`,
       `Working preferences.md`, `Mission.md`, other memory-source files, and the most
       recent status file per active project.

    4. Rebuild <vault>/index.md's TOC deterministically from the filesystem.

Usage:
    sync-memory-vault.py --vault "/path/to/vault" [--dry-run] [--lookback N] [--skip-status] [--skip-readme] [--skip-index] [--model NAME]

Designed to be run nightly via launchd (see com.user.memory-vault-sync.plist.tmpl).

Safety:
    - Status files for past dates are never overwritten.
    - Today's status file is spliced between <!-- BEGIN:claude-status --> markers, so
      user notes outside the markers are preserved.
    - Anything outside the index.md splice markers is preserved.
    - Logs every action to <vault>/.sync.log.
    - --dry-run prints what would be done without calling claude or writing files.

Cost:
    - One `claude -p` call per (date, project) pair with activity.
    - One more for the index refresh.
    - Override default model via CLAUDE_SYNC_MODEL env var (e.g. CLAUDE_SYNC_MODEL=haiku).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

CLAUDE_PROJECTS_DIR = Path.home() / ".claude" / "projects"


# ---- logging -------------------------------------------------------------

def log(vault: Path, msg: str) -> None:
    vault.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{ts}] {msg}\n"
    sys.stdout.write(line)
    try:
        with (vault / ".sync.log").open("a") as f:
            f.write(line)
    except OSError:
        pass


# ---- jsonl helpers -------------------------------------------------------

def list_jsonls(project_dir: Path) -> list[Path]:
    return sorted(project_dir.glob("*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)


def first_cwd_in_file(jsonl: Path) -> str | None:
    try:
        with jsonl.open() as f:
            for line in f:
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    continue
                cwd = record.get("cwd")
                if cwd:
                    return cwd
    except OSError:
        return None
    return None


def project_name_from_cwd(cwd: str) -> str:
    p = Path(cwd)
    return p.name or p.parts[-1] or "root"


def extract_transcript_text(jsonl: Path, max_chars: int = 30_000) -> str:
    """Extract user+assistant text from a JSONL transcript, truncated to max_chars from the end."""
    parts: list[str] = []
    try:
        with jsonl.open() as f:
            for line in f:
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    continue
                msg = record.get("message", {})
                role = msg.get("role")
                content = msg.get("content")
                if not role or content is None:
                    continue
                if isinstance(content, str):
                    text = content
                elif isinstance(content, list):
                    text_parts = []
                    for block in content:
                        if isinstance(block, dict) and block.get("type") == "text":
                            text_parts.append(block.get("text", ""))
                    text = "\n".join(text_parts)
                else:
                    continue
                ts = record.get("timestamp", "")
                parts.append(f"[{ts}] {role}: {text[:2000]}")
    except OSError:
        return ""
    full = "\n\n".join(parts)
    if len(full) > max_chars:
        full = "...[truncated]...\n" + full[-max_chars:]
    return full


def read_local_claude_md(cwd: str) -> str | None:
    candidate = Path(cwd) / "CLAUDE.md"
    if candidate.exists() and candidate.is_file():
        try:
            return candidate.read_text()[:8_000]
        except OSError:
            return None
    return None


# ---- session grouping (date, project) -----------------------------------

def collect_sessions_by_date_and_project(
    projects_dir: Path, lookback_days: int
) -> dict[tuple[str, str], dict]:
    """
    Walk ~/.claude/projects/<encoded>/*.jsonl. Group by (date, project_name).
    date = jsonl mtime date (local).
    project_name = decoded from the first `cwd` field inside the jsonl.

    Returns: {(date_iso, project_name): {"cwd": str, "jsonls": [Path, ...]}}
    """
    cutoff = datetime.now() - timedelta(days=lookback_days)
    by_pair: dict[tuple[str, str], dict] = {}

    for project_dir in projects_dir.iterdir():
        if not project_dir.is_dir():
            continue
        for jsonl in project_dir.glob("*.jsonl"):
            try:
                mtime = datetime.fromtimestamp(jsonl.stat().st_mtime)
            except OSError:
                continue
            if mtime < cutoff:
                continue
            cwd = first_cwd_in_file(jsonl)
            if not cwd:
                continue
            cwd_path = Path(cwd).resolve() if cwd else None
            noise_paths = {Path("/"), Path.home().resolve()}
            if cwd_path in noise_paths:
                continue
            if cwd_path and (cwd_path / ".claude-sync-skip").exists():
                continue
            project_name = project_name_from_cwd(cwd)
            date_str = mtime.date().isoformat()
            key = (date_str, project_name)
            if key not in by_pair:
                by_pair[key] = {"cwd": cwd, "jsonls": []}
            by_pair[key]["jsonls"].append(jsonl)

    return by_pair


# ---- claude -p call -----------------------------------------------------

def call_claude(prompt: str, model: str | None = None) -> str:
    cmd = ["claude", "-p", prompt]
    if model:
        cmd = ["claude", "-p", "--model", model, prompt]
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=180,
        )
    except FileNotFoundError:
        return "ERROR: `claude` CLI not found in PATH."
    except subprocess.TimeoutExpired:
        return "ERROR: claude -p timed out after 180s."
    if result.returncode != 0:
        return f"ERROR: claude -p exited {result.returncode}\nstderr: {result.stderr[:1000]}"
    return result.stdout.strip()


# ---- splice region helpers ----------------------------------------------

def _extract_region(text: str, region: str) -> str | None:
    """Return content between <!-- BEGIN:{region} --> and <!-- END:{region} -->, or None if missing."""
    begin_re = re.compile(rf"<!--\s*BEGIN:{re.escape(region)}\b.*?-->", re.DOTALL)
    end_re = re.compile(rf"<!--\s*END:{re.escape(region)}\s*-->")
    bm = begin_re.search(text)
    em = end_re.search(text)
    if not bm or not em or bm.end() > em.start():
        return None
    return text[bm.end():em.start()].strip("\n")


def splice_region(text: str, region: str, new_content: str) -> str | None:
    """Replace content between <!-- BEGIN:{region} --> and <!-- END:{region} -->. Return None if markers missing."""
    begin_re = re.compile(rf"<!--\s*BEGIN:{re.escape(region)}\b.*?-->", re.DOTALL)
    end_re = re.compile(rf"<!--\s*END:{re.escape(region)}\s*-->")
    bm = begin_re.search(text)
    em = end_re.search(text)
    if not bm or not em or bm.end() > em.start():
        return None
    return text[:bm.end()] + "\n\n" + new_content.strip() + "\n\n" + text[em.start():]


# ---- memory-source tag + entry summary ----------------------------------

def _has_memory_source_tag(md_path: Path) -> bool:
    """Return True if the file's YAML frontmatter has `memory-source` in its `tags:` list."""
    try:
        text = md_path.read_text()
    except OSError:
        return False
    if not text.startswith("---"):
        return False
    end = text.find("\n---", 3)
    if end == -1:
        return False
    fm = text[3:end]
    in_tags = False
    for raw in fm.splitlines():
        stripped = raw.strip()
        if stripped.startswith("tags:"):
            in_tags = True
            continue
        if in_tags:
            if stripped.startswith("-"):
                if stripped.lstrip("- ").strip() == "memory-source":
                    return True
            elif stripped and not stripped.startswith(" ") and ":" in stripped:
                in_tags = False
    return False


def _entry_summary(md_path: Path) -> str:
    """Return a one-line summary for an entry: the first non-empty, non-heading line of body."""
    try:
        text = md_path.read_text()
    except OSError:
        return ""
    in_frontmatter = False
    seen_frontmatter_open = False
    for raw in text.splitlines():
        line = raw.strip()
        if line == "---":
            if not seen_frontmatter_open:
                seen_frontmatter_open = True
                in_frontmatter = True
                continue
            in_frontmatter = False
            continue
        if in_frontmatter:
            continue
        if not line:
            continue
        if line.startswith("#"):
            continue
        if line.startswith(">"):  # blockquote — usually instructions, not a description
            continue
        return line.rstrip()
    return ""


# ---- README stub marker -------------------------------------------------

# Stub-detection marker. Present means: README is still a placeholder, safe to
# overwrite. Absent means: someone (user or LLM) has put real content in.
README_AUTO_MARKER = "_(Auto-created by sync."


# ---- status file generation ---------------------------------------------

STATUS_PROMPT = """You are summarizing one day of Claude Code activity on a project. Output goes into `projects/{project_name}/{date}_status.md` for the user to review.

# Project
- Name: {project_name}
- Date: {date}

# Project README (purpose, status — may be empty)
{readme}

# Prior 2 status files (for continuity)
{prior_status}

# Transcript of today's Claude session(s)
{transcript}

---

Output EXACTLY this format. No preamble, no closing remark, no code fences:

## What you worked on

2–5 bullets. Concrete things that actually happened: changes made, files touched, decisions reached, blockers hit. Use specific filenames and function names where they appeared. Not narration of the conversation — outcomes only.

## Recommended next steps

1–3 bullets. The obvious next moves given where things ended up. Each bullet must be actionable (a verb + a thing). If nothing concrete suggests itself from the transcript, write a single bullet: `- (no obvious next step — review state and decide)`.

Rules:
- No platitudes ("nice work today!").
- No padding. If a section has nothing real, write `(none)`.
- Be specific. Use real names from the transcript.
"""


def render_status_file(date_str: str, project_name: str, body: str) -> str:
    return f"""---
tags:
  - status
  - auto-synced
project: {project_name}
date: {date_str}
---

# {project_name} — {date_str}

<!-- BEGIN:claude-status (auto-generated by sync-memory-vault.py; user notes can go outside the markers and will be preserved) -->

{body.strip()}

<!-- END:claude-status -->
"""


def _read_text_safe(p: Path, cap: int) -> str:
    try:
        return p.read_text()[:cap]
    except OSError:
        return ""


def generate_status_file(
    vault: Path,
    date_str: str,
    project_name: str,
    jsonls: list[Path],
    cwd: str,
    model: str | None,
    dry_run: bool,
) -> None:
    today = datetime.now().date().isoformat()
    project_dir = vault / "projects" / project_name
    out_path = project_dir / f"{date_str}_status.md"

    if out_path.exists() and date_str < today:
        log(vault, f"skip status {project_name} {date_str}: file exists and date is frozen")
        return

    if not dry_run:
        project_dir.mkdir(parents=True, exist_ok=True)
        readme = project_dir / "README.md"
        if not readme.exists():
            readme.write_text(
                f"---\ntags:\n  - project\ncreated: {date_str}\n---\n\n"
                f"# {project_name}\n\n"
                f"{README_AUTO_MARKER} Add a one-paragraph description: what this project is, why it matters, where you are right now.)_\n"
            )

    readme = project_dir / "README.md"

    transcripts = []
    for jsonl in jsonls:
        text = extract_transcript_text(jsonl, max_chars=30_000)
        if text.strip():
            transcripts.append(text)
    transcript = "\n\n---\n\n".join(transcripts)
    if not transcript.strip():
        log(vault, f"skip status {project_name} {date_str}: empty transcript")
        return

    readme_text = _read_text_safe(readme, 2_000) if readme.exists() else "(no README)"

    prior_paths = sorted(
        [p for p in project_dir.glob("*_status.md") if p.name < out_path.name],
        reverse=True,
    )[:2]
    prior_text = "\n\n---\n\n".join(_read_text_safe(p, 1_500) for p in prior_paths) or "(no prior status files)"

    prompt = STATUS_PROMPT.format(
        project_name=project_name,
        date=date_str,
        readme=readme_text,
        prior_status=prior_text,
        transcript=transcript,
    )

    log(vault, f"generating status {project_name} {date_str} ({len(jsonls)} jsonl(s))")
    if dry_run:
        log(vault, f"  [dry-run] would call claude -p (~{len(prompt)} chars) → {out_path.relative_to(vault)}")
        return

    body = call_claude(prompt, model=model)
    if body.startswith("ERROR:"):
        log(vault, f"  {project_name} {date_str}: {body.splitlines()[0]}")
        return

    if out_path.exists():
        existing = out_path.read_text()
        spliced = splice_region(existing, "claude-status", body)
        if spliced is not None:
            out_path.write_text(spliced)
            log(vault, f"  updated {out_path.relative_to(vault)}")
            return

    out_path.write_text(render_status_file(date_str, project_name, body))
    log(vault, f"  wrote {out_path.relative_to(vault)}")


# ---- README stub population ---------------------------------------------

README_PROMPT = """You are writing the README.md body for a Claude Code project the user hasn't described yet. The folder is `projects/{project_name}/`. Infer the project's purpose, stack, and current state from the recent status files below.

Output EXACTLY one short paragraph (2–4 sentences). Third person, declarative. No preamble, no closing remark, no headers, no code fences. The paragraph will be inserted directly under a `# {project_name}` heading.

Rules:
- Be concrete. Use real frameworks, file names, and decisions from the status files where present.
- Sentence 1: what this project is.
- Sentence 2 (optional): tech stack / approach, only if the status files clearly indicate one.
- Sentence 3 (optional): current state, drawing from the most recent status file.
- If the activity looks like one-off exploration, learning, or setup — not an ongoing project — write a single sentence starting with: `(Ephemeral activity, not an ongoing project.)` then a clause describing what it was.
- If the status files genuinely don't reveal what this is, output exactly: `(Auto-created — needs a description. The sync couldn't infer one from recent activity.)`

# Project name
{project_name}

# Recent status files (most recent first)
{status_content}
"""


def _extract_created_date(text: str) -> str | None:
    """Pull the `created: YYYY-MM-DD` line out of frontmatter if present."""
    if not text.startswith("---"):
        return None
    end = text.find("\n---", 3)
    if end == -1:
        return None
    for line in text[3:end].splitlines():
        stripped = line.strip()
        if stripped.startswith("created:"):
            return stripped.split(":", 1)[1].strip()
    return None


def populate_auto_readme(
    vault: Path,
    project_name: str,
    model: str | None,
    dry_run: bool,
) -> None:
    project_dir = vault / "projects" / project_name
    readme = project_dir / "README.md"
    if not readme.exists():
        return
    text = readme.read_text()
    if README_AUTO_MARKER not in text:
        return  # User or prior run has put real content in — leave alone.

    statuses = sorted(project_dir.glob("*_status.md"), reverse=True)[:3]
    if not statuses:
        log(vault, f"skip README {project_name}: no status files to infer from")
        return

    status_content = "\n\n---\n\n".join(_read_text_safe(p, 2_500) for p in statuses)
    prompt = README_PROMPT.format(project_name=project_name, status_content=status_content)

    log(vault, f"populating README for {project_name} (from {len(statuses)} status file(s))")
    if dry_run:
        log(vault, f"  [dry-run] would call claude -p (~{len(prompt)} chars) → projects/{project_name}/README.md")
        return

    body = call_claude(prompt, model=model)
    if body.startswith("ERROR:"):
        log(vault, f"  README {project_name}: {body.splitlines()[0]}")
        return

    created = _extract_created_date(text) or datetime.now().date().isoformat()
    readme.write_text(
        f"---\ntags:\n  - project\ncreated: {created}\n---\n\n"
        f"# {project_name}\n\n"
        f"{body.strip()}\n"
    )
    log(vault, f"  wrote projects/{project_name}/README.md")


# ---- TOC builder (deterministic) ----------------------------------------

def build_toc_from_filesystem(vault: Path) -> tuple[str, dict[str, int]]:
    """Return (toc_markdown, counts) by scanning vault root + projects/ + people/."""
    sections: list[str] = []
    counts: dict[str, int] = {}

    # Memory sources: markdown files at vault root tagged memory-source
    memory_lines: list[str] = []
    for md in sorted(vault.glob("*.md"), key=lambda p: p.name.lower()):
        if md.name == "index.md":
            continue
        if _has_memory_source_tag(md):
            name = md.stem
            summary = _entry_summary(md)
            memory_lines.append(f"- [[{name}]] — {summary}" if summary else f"- [[{name}]]")
    counts["memory_sources"] = len(memory_lines)
    sections.append("## Memory sources\n" + ("\n".join(memory_lines) if memory_lines else "_(none)_"))

    # Projects: each subdir of projects/
    project_lines: list[str] = []
    projects_dir = vault / "projects"
    if projects_dir.exists():
        for proj_dir in sorted(projects_dir.iterdir(), key=lambda p: p.name.lower()):
            if not proj_dir.is_dir():
                continue
            readme = proj_dir / "README.md"
            summary = _entry_summary(readme) if readme.exists() else ""
            statuses = sorted(proj_dir.glob("*_status.md"), reverse=True)
            last_active = statuses[0].stem.replace("_status", "") if statuses else None
            line = f"- [[{proj_dir.name}]]"
            if summary:
                line += f" — {summary}"
            if last_active:
                line += f" _(last active {last_active})_"
            project_lines.append(line)
    counts["projects"] = len(project_lines)
    sections.append("## Projects\n" + ("\n".join(project_lines) if project_lines else "_(none)_"))

    # People
    people_lines: list[str] = []
    people_dir = vault / "people"
    if people_dir.exists():
        for md in sorted(people_dir.glob("*.md"), key=lambda p: p.name.lower()):
            name = md.stem
            summary = _entry_summary(md)
            people_lines.append(f"- [[{name}]] — {summary}" if summary else f"- [[{name}]]")
    counts["people"] = len(people_lines)
    sections.append("## People\n" + ("\n".join(people_lines) if people_lines else "_(none)_"))

    return "\n\n".join(sections), counts


# ---- context block (LLM-generated) --------------------------------------

REFRESH_PROMPT = """You are rewriting the top user-context block of a memory vault's index.md. This block is loaded at the start of every Claude Code conversation. It must fit in ~250 words.

Output EXACTLY these five Markdown sections, in this order, with these headers:

## About

One or two sentences. Who the user is, what they do, the defining context of their work right now. Be specific (role, stage, situation), not generic. PRIMARY SOURCE: the "About me.md" file below.

## Mission

The user's 3-year goal or driving aim, in 2–3 sentences. Inline the real content — do not just point at the Mission.md file. Capture the *why* if present.

## Currently active

A bullet list of 2–4 active projects. Each one line: `- [[Project Name]] — one-line current status`. Use the latest status file per project for the status line — paraphrase, don't quote.

## Core principles

A bullet list of 0–5 frameworks/values/principles the user actually operates by, each one short line. If the sources don't mention any explicit principles, write `_(none yet — add to memory-source files when they emerge)_` and skip the bullets.

## Working preferences

A bullet list of 2–5 short lines on how the user wants Claude to work with them (style, conventions, tools, things to avoid). PRIMARY SOURCE: the "Working preferences.md" file below.

Rules:
- No platitudes. If a source is empty, say `_(empty)_` instead of fabricating.
- Use `[[wikilinks]]` for project folder names (match exactly what's under `projects/`).
- No preamble, no closing remark, no code fences. Output the headers and content directly.

# Sources

## About me ({about_me_path})
{about_me_source}

## Working preferences ({working_prefs_path})
{working_prefs_source}

## Mission ({mission_path})
{mission_source}

## Other memory-source files at vault root
{other_memory_sources}

## Most recent status per active project (last 14 days)
{projects_source}

## Global CLAUDE.md (~/.claude/CLAUDE.md, if present — fallback only)
{global_claude_md}

## Current top context block (for reference; rewrite, don't blindly copy)
{current_top_block}
"""


def gather_context_sources(vault: Path, max_chars: int = 10_000) -> dict[str, str]:
    def read(p: Path, cap: int) -> str:
        try:
            return p.read_text()[:cap]
        except OSError:
            return ""

    about_me_path = vault / "About me.md"
    working_prefs_path = vault / "Working preferences.md"
    mission_path = vault / "Mission.md"

    about_me = read(about_me_path, 2_000) if about_me_path.exists() else "(no About me.md)"
    working_prefs = read(working_prefs_path, 2_000) if working_prefs_path.exists() else "(no Working preferences.md)"
    mission = read(mission_path, 2_000) if mission_path.exists() else "(no Mission.md)"

    other_blobs: list[str] = []
    seen = {about_me_path.name, working_prefs_path.name, mission_path.name, "index.md"}
    for md in sorted(vault.glob("*.md"), key=lambda p: p.name.lower()):
        if md.name in seen:
            continue
        if _has_memory_source_tag(md):
            other_blobs.append(f"### {md.stem}\n{read(md, 1_500)}")
    other_memory_sources = "\n\n".join(other_blobs) if other_blobs else "(none)"

    projects_dir = vault / "projects"
    project_blobs: list[str] = []
    cutoff = datetime.now() - timedelta(days=14)
    if projects_dir.exists():
        for proj_dir in sorted(projects_dir.iterdir(), key=lambda p: p.name.lower()):
            if not proj_dir.is_dir():
                continue
            readme = proj_dir / "README.md"
            readme_snippet = read(readme, 1_000) if readme.exists() else ""
            statuses = sorted(proj_dir.glob("*_status.md"), reverse=True)
            recent_status_text = ""
            recent_status_date = ""
            if statuses:
                latest = statuses[0]
                try:
                    mtime = datetime.fromtimestamp(latest.stat().st_mtime)
                except OSError:
                    mtime = None
                if mtime and mtime >= cutoff:
                    recent_status_text = read(latest, 1_500)
                    recent_status_date = latest.stem.replace("_status", "")
            blob_parts = [f"### {proj_dir.name}"]
            if readme_snippet:
                blob_parts.append(f"**README:**\n{readme_snippet}")
            if recent_status_text:
                blob_parts.append(f"**Latest status ({recent_status_date}):**\n{recent_status_text}")
            if len(blob_parts) > 1:
                project_blobs.append("\n\n".join(blob_parts))
    projects_source = "\n\n".join(project_blobs) if project_blobs else "(no recent project activity)"

    global_claude_md_path = Path.home() / ".claude" / "CLAUDE.md"
    global_claude_md = read(global_claude_md_path, 2_000) if global_claude_md_path.exists() else "(no global CLAUDE.md)"

    index_path = vault / "index.md"
    current_top_block = ""
    if index_path.exists():
        current = index_path.read_text()
        block = _extract_region(current, "context-block")
        current_top_block = block if block is not None else "(no context-block markers found in current index.md)"
    else:
        current_top_block = "(no index.md)"

    sources = {
        "about_me_path": "About me.md",
        "working_prefs_path": "Working preferences.md",
        "mission_path": "Mission.md",
        "about_me_source": about_me.strip(),
        "working_prefs_source": working_prefs.strip(),
        "mission_source": mission.strip(),
        "other_memory_sources": other_memory_sources.strip(),
        "projects_source": projects_source.strip(),
        "global_claude_md": global_claude_md.strip(),
        "current_top_block": current_top_block.strip(),
    }

    total = sum(len(v) for v in sources.values())
    if total > max_chars:
        for key in ("projects_source", "other_memory_sources"):
            overflow = sum(len(v) for v in sources.values()) - max_chars
            if overflow <= 0:
                break
            if len(sources[key]) > overflow + 50:
                sources[key] = sources[key][: len(sources[key]) - overflow] + "\n...[truncated]"
    return sources


def refresh_index(vault: Path, model: str | None, dry_run: bool) -> None:
    index_path = vault / "index.md"
    if not index_path.exists():
        log(vault, f"index refresh: skip — {index_path} does not exist")
        return

    current = index_path.read_text()

    toc_body, counts = build_toc_from_filesystem(vault)
    total = sum(counts.values())
    log(vault, f"index refresh: TOC built ({total} entries: " +
        f"memory_sources={counts['memory_sources']}, projects={counts['projects']}, people={counts['people']})")

    sources = gather_context_sources(vault)
    prompt = REFRESH_PROMPT.format(**sources)

    if dry_run:
        log(vault, f"  [dry-run] would call claude -p (~{len(prompt)} chars) for top block")
        log(vault, f"  [dry-run] would splice TOC + top block into {index_path.relative_to(vault)}")
        return

    new_top = call_claude(prompt, model=model)
    if new_top.startswith("ERROR:"):
        log(vault, f"index refresh: {new_top.splitlines()[0]} — leaving index.md unchanged")
        return

    after_top = splice_region(current, "context-block", new_top)
    if after_top is None:
        log(vault, "index refresh: <!-- BEGIN:context-block --> markers missing; skipping")
        return
    final = splice_region(after_top, "toc", toc_body)
    if final is None:
        log(vault, "index refresh: <!-- BEGIN:toc --> markers missing; skipping")
        return

    today = datetime.now().strftime("%Y-%m-%d")
    final = re.sub(r"(?m)^updated:\s*.*$", f"updated: {today}", final, count=1)
    final = re.sub(r"(?m)^- Last updated:.*$", f"- Last updated: {today}", final, count=1)
    final = re.sub(
        r"(?m)^- Memory sources:.*$",
        f"- Memory sources: {counts['memory_sources']} · Projects: {counts['projects']} · People: {counts['people']}",
        final, count=1,
    )

    index_path.write_text(final)
    log(vault, f"index refresh: wrote {index_path.relative_to(vault)}")


# ---- main ---------------------------------------------------------------

def main() -> int:
    parser = argparse.ArgumentParser(description="Nightly sync for a memory vault scaffolded by init-memory-vault.")
    parser.add_argument("--vault", required=True, help="Absolute path to the memory vault root")
    parser.add_argument("--lookback", type=int, default=14, help="Days to look back for Claude sessions (default 14)")
    parser.add_argument("--dry-run", action="store_true", help="Don't call claude or write files; just log the plan")
    parser.add_argument("--model", default=os.environ.get("CLAUDE_SYNC_MODEL"), help="Override claude -p model (e.g. haiku)")
    parser.add_argument("--skip-status", action="store_true", help="Skip per-project per-date status log generation")
    parser.add_argument("--skip-readme", action="store_true", help="Skip auto-stub README population")
    parser.add_argument("--skip-index", action="store_true", help="Skip the index.md refresh")
    args = parser.parse_args()

    vault = Path(args.vault).expanduser().resolve()
    if not vault.exists():
        sys.stderr.write(f"vault path does not exist: {vault}\n")
        return 2

    log(vault, f"=== sync run start (vault={vault}, dry_run={args.dry_run}, lookback={args.lookback}d, skip_status={args.skip_status}, skip_readme={args.skip_readme}, skip_index={args.skip_index}) ===")

    if not args.dry_run and not shutil.which("claude"):
        log(vault, "claude CLI not found in PATH; aborting (use --dry-run to preview)")
        return 3

    if not args.skip_status:
        if CLAUDE_PROJECTS_DIR.exists():
            sessions = collect_sessions_by_date_and_project(CLAUDE_PROJECTS_DIR, args.lookback)
            log(vault, f"found {len(sessions)} (date, project) pairs in the last {args.lookback} days")
            for (date_str, project_name), info in sorted(sessions.items()):
                try:
                    generate_status_file(
                        vault, date_str, project_name, info["jsonls"], info["cwd"],
                        args.model, args.dry_run,
                    )
                except Exception as e:
                    log(vault, f"error on {project_name} {date_str}: {type(e).__name__}: {e}")
        else:
            log(vault, "no ~/.claude/projects/ directory found; skipping status logs")
    else:
        log(vault, "status logs skipped (--skip-status)")

    if not args.skip_readme:
        projects_dir_vault = vault / "projects"
        if projects_dir_vault.exists():
            for proj_dir in sorted(projects_dir_vault.iterdir(), key=lambda p: p.name.lower()):
                if not proj_dir.is_dir():
                    continue
                try:
                    populate_auto_readme(vault, proj_dir.name, args.model, args.dry_run)
                except Exception as e:
                    log(vault, f"error populating README for {proj_dir.name}: {type(e).__name__}: {e}")
    else:
        log(vault, "README stub population skipped (--skip-readme)")

    if not args.skip_index:
        try:
            refresh_index(vault, args.model, args.dry_run)
        except Exception as e:
            log(vault, f"error on index refresh: {type(e).__name__}: {e}")
    else:
        log(vault, "index refresh skipped (--skip-index)")

    log(vault, "=== sync run end ===")
    return 0


if __name__ == "__main__":
    sys.exit(main())
