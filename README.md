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

## Download
- **GitHub ZIP:** Code → Download ZIP, then unzip.
- **Git:**
  `ash
  git clone https://github.com/<your-username>/<repo-name>.git
  cd <repo-name>
  `

## Requirements
- Windows (tested) / Python 3.10+
- [Ollama](https://ollama.com) installed and running
- At least one Ollama model pulled
- Node.js only if you want to build the desktop .exe

## Quick start (Windows)
1. Install Ollama.
2. Pull a model:
   `powershell
   ollama pull deepseek-coder-v2:lite
   `
   (Optional faster small model: ollama pull qwen3:4b)
3. Start the local server:
   `powershell
   python server.py 3001
   `
4. Open: http://localhost:3001/

## How to use
- Select a model from the top bar or **Models** panel.
- Type a message and press **Enter**.
- Use **Web Search** only when you need fresh/live web info.
- Use **Prompts** for reusable prompts (/command).
- Use **Memory** to save local preferences/facts.
- Use **Unload model (free RAM)** in Models when done.

## Desktop app (optional)
The portable .exe is not included in this repo. Build it locally:
`powershell
cd desktop
npm install
npx electron-builder --win portable
`
Built file: desktop/dist/Local AI Workspace.exe

## RAM safety
Configured for single-model local use (capped context/output, keep-alive, unload on model switch). Adjust in pp.js and desktop/main.js if your machine has more/less RAM.

## Security
- No secrets/tokens included.
- .gitignore blocks env files, keys/certs, logs, builds, node_modules.
- Review before push; use gh auth login / SSH / Credential Manager (never token-in-URL).

## License
MIT

