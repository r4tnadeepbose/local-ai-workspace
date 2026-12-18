# Local AI Workspace

A local-first desktop AI workspace built on [Ollama](https://ollama.com). It runs a local chat UI, local model management, local Whisper STT (optional), and web-search-backed answers when enabled.

## Screenshots

### Desktop
![Chat home](screenshots/chat-home.png)

### Mobile
![Mobile view](screenshots/mobile-view.png)

## Features
- Local Ollama chat (streaming)
- Model manager (list/pull/use/delete, warm up, unload for RAM)
- Prompts library (/command)
- Memory (local)
- Project knowledge/files, attachments
- Web search + deep research mode (optional)
- Notes/tasks/calendar, artifacts, skills, MCP tools, compare, cookbook
- Local STT endpoint (/api/stt) with Whisper.cpp (if installed) / Windows SAPI fallback
- Desktop launcher (Electron portable exe)

## Run (dev)
`ash
cd ollama-chat
python server.py 3001
`
Open http://localhost:3001/ollama-chat/.

## Desktop app
See desktop/ (Electron + electron-builder).

## RAM safety
The app is configured for single-model local use with capped context/output and keep-alive unloading. Adjust in pp.js and desktop/main.js.

## Security
- No secrets/tokens included.
- .gitignore blocks env files, keys, logs, builds, node_modules.
- Review before push; use gh auth login / SSH / Credential Manager (never token-in-URL).

## License
MIT
