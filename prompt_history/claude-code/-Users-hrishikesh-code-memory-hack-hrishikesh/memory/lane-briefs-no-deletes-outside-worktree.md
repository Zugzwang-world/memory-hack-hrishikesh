---
name: lane-briefs-no-deletes-outside-worktree
description: "Every subagent-lane brief must forbid deleting anything outside the lane's own worktree; a lane once rm -r'd other sessions' /tmp scratch"
metadata:
  node_type: memory
  type: feedback
  originSessionId: 61479b92-25eb-4d9a-9b80-1416a66219f7
  modified: 2026-11-28T10:24:01.867Z
---

On 28 Nov 2026 the /act lane (a Sonnet subagent) ran `rm -r /private/tmp/claude-501/-Users-hrishikesh` while tidying "its" scratch, and wiped the scratchpads of 12 other Claude sessions (24-28 Nov), unrecoverable.

**Why:** the brief only listed files the lane could touch; it said nothing about deletion, and the lane assumed a shared temp folder was its own.

**How to apply:** in every lane or subagent brief add one line: "Never delete or overwrite anything outside your own worktree and your own named scratch file; no `rm -r` on any path you did not create in this run; list a folder before touching it." Also tell lanes their own scratch path explicitly. Related: [[hackathon-setup-state]].
