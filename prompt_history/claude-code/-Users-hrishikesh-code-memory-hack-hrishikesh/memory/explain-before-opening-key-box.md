---
name: explain-before-opening-key-box
description: "Before opening the hidden key box (key-ask), say exactly what to paste and what the key is for; do not retry it blind"
metadata:
  node_type: memory
  type: feedback
  originSessionId: 5ab7255c-2325-46cb-8720-a3b71385c70d
  modified: 2026-11-28T05:33:18.978Z
---

Tell the user in plain words what goes into a hidden key box and what it is for before opening it, and if it closes empty, stop retrying.

**Why:** on 2026-11-28 three real key-ask boxes for OPENROUTER_API_KEY closed with nothing saved. The user did not know what to paste and took the OpenRouter key to be for the coding assistant, saying they would use their own Claude. The tooling was fine: a dummy "test" saved end to end with a scratch KIT_KEYS_FILE.
**How to apply:** say "this key is for your system's runtime LLM calls, not for me" and what to paste before launching; if a box closes empty, test with a dummy name and a scratch KIT_KEYS_FILE, then ask the user instead of reopening the real box. See [[hackathon-setup-state]].
