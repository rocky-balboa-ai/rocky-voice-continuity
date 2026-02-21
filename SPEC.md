# Rocky Voice — Session Continuity Feature

## Goal
Add context continuity to the Rocky Voice Widget so that when Fred opens a new ElevenLabs voice session, the agent has awareness of recent conversations.

## Architecture

### Current State
- `serve-https.py` — Python HTTPS server on port 8888, proxies `/api/rocky` → OpenClaw gateway
- `rocky-voice-widget.html` — Frontend with ElevenLabs Conversational AI SDK, has `ask_rocky` client tool
- ElevenLabs agent starts fresh every session (no memory of past conversations)
- OpenClaw main session (`agent:main:openai-user:rocky-voice-widget`) persists across sessions but ElevenLabs layer doesn't

### Implementation Plan

#### 1. New endpoint: `GET /api/voice-context`
Add to `serve-https.py`:
- Reads `voice-session-summary.md` from a configurable path (default: `/Users/rockybalboa/clawd/memory/voice-session-summary.md`)
- Returns JSON: `{"summary": "...", "updated": "ISO timestamp"}`
- If file doesn't exist, return `{"summary": "", "updated": null}`
- Keep it simple — just a file read, no extra processing

#### 2. New endpoint: `POST /api/voice-context/update`  
Add to `serve-https.py`:
- Called by the widget when a voice session ENDS
- Accepts JSON: `{"transcript": "summary of this session's conversation"}`
- Sends the transcript to OpenClaw with a system prompt asking it to update the voice session summary
- OpenClaw writes/updates `voice-session-summary.md` with a rolling summary (last 3-5 sessions worth of context)
- This keeps the summary fresh and managed by Rocky himself

#### 3. Widget changes (`rocky-voice-widget.html`)
On session start (`toggleCall` → start path):
- Before calling `Conversation.startSession()`, fetch `GET /api/voice-context`
- Pass the summary into ElevenLabs via `overrides.agent.prompt.prompt` (dynamic system prompt override)
- The override appends context to the agent's existing system prompt:
  ```
  \n\n[Recent Voice Session Context]\n{summary}
  ```

On session end:
- Collect the transcript from the `#transcript` div (all messages accumulated during the session)
- POST to `/api/voice-context/update` with the transcript
- This triggers Rocky to update the summary file

#### 4. Create initial summary file
Create `/Users/rockybalboa/clawd/memory/voice-session-summary.md` with:
```markdown
---
type: voice-session-summary
updated: null
---
# Voice Session Summary
No previous sessions recorded yet.
```

## Key Design Decisions
- **Self-maintaining summary**: Rocky (via OpenClaw) maintains the summary, not the Python server. This means the summary is intelligent, not just a raw log dump.
- **Rolling window**: Keep context from last 3-5 sessions to avoid token bloat. The OpenClaw prompt for updating should instruct: "Keep only the most relevant recent context, max 500 words."
- **Graceful degradation**: If the summary file is missing or the context endpoint fails, the widget proceeds normally without context (current behavior).
- **No ElevenLabs dashboard changes needed**: We use the SDK's `overrides` parameter to inject context dynamically, no need to modify the agent config on ElevenLabs.

## Files to Modify
1. `serve-https.py` — Add 2 new endpoints
2. `rocky-voice-widget.html` — Add context fetch on start, transcript POST on end

## Files to Create
1. `/Users/rockybalboa/clawd/memory/voice-session-summary.md` — Initial empty summary

## Testing
- Start server, open widget, start a session → should fetch context (empty first time)
- Have a conversation, end session → should POST transcript and trigger summary update
- Start a NEW session → should now have context from the previous one
- Verify graceful degradation: delete summary file, start session → should work fine without context

## Constraints
- Keep the Python server simple (stdlib only, no pip dependencies)
- Don't break existing functionality — all current behavior must work exactly as before
- CORS headers must cover the new endpoints
- Max summary size: 2000 chars (to keep ElevenLabs prompt reasonable)
- The OpenClaw call for summary update should use a DIFFERENT user identifier to avoid polluting the main voice session (use `rocky-voice-summary-updater`)
