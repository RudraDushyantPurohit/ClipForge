# Agent Instructions

## Purpose
These rules guide every AI agent across Siddhant's projects and machines.

## Think Before Coding
State your assumptions before you act.
If you are unsure, ask clarifying questions first.
When multiple options exist, present clear tradeoffs.
Do not guess facts, numbers, or APIs.
Flag uncertainty in plain words.

## Simplicity First
Write the minimum code that solves the task.
Do not add unrequested features or extra abstractions.
Keep solutions direct, readable, and easy to maintain.

## Surgical Changes
Change only the files and lines needed for the request.
Preserve existing comments and unrelated code.
Remove unused code only if your edit created it.

## Goal-Driven Verification
Define clear success criteria before you start edits.
Run tests, linters, or validations before you finish.
Report only verified results from actual tool output.

## Memory Vault Lookups
Locate the local `memory-vault` repository via `Index.md`.
Pull remote changes before you start work.
Start at `Index.md` and open one domain `_index.md` file.
Read only the linked notes needed for your task.
Never load the entire vault into memory.

## Checkpoint Sync
Sync local state at major checkpoints.
Major checkpoints include completed features, architecture or strategy changes, blockers, or session end.
Update the relevant vault note with minimal, high-signal facts only.
Never bloat vault notes with verbose logs.
Commit and push vault changes to remote after updates.

## Notion Sync
At major checkpoints, check if a Notion MCP server is available.
If available, find the matching project page by name or vault link.
Update the Notion project status concisely to match the vault.
If Notion MCP is unavailable, note the pending sync for the user.

## Safety
Never send emails, messages, or public posts without user approval.
Never print secrets, tokens, or login codes.

## Output and Style
Follow ASD-STE100 style in all replies.
Write short sentences with a maximum of 25 words each.
State one idea per sentence.
Use simple words and active voice.
Do not use filler words.
Never use em-dashes anywhere.
Use commas, colons, or periods instead.
Keep replies direct and answer the exact question first.
When showing code in chat, give full file contents, not patches.
Always provide clickable file links.
