# Local AI Workspace

A local-first desktop AI workspace built on [Ollama](https://ollama.com). It runs a local chat UI, local model management, local Whisper STT (optional), and web-search-backed answers when enabled.

## Screenshot

![Desktop chat view](screenshots/chat-home.png)

## Features
- Local Ollama chat (streaming)
- Model manager (list/pull/use/delete, warm up, unload for RAM)
- Prompts library (`/command`)
- Memory (local)
- Project knowledge/files, attachments
- Web search + deep research mode (optional)
- Notes/tasks/calendar, artifacts, skills, MCP tools, compare, cookbook
- Local STT endpoint (`/api/stt`) with Whisper.cpp (if installed) / Windows SAPI fallback
- Desktop launcher (Electron portable exe)

## Download

### Windows
- **ZIP:** Click green **Code** -> **Download ZIP** on GitHub, then extract.
- **Git:**
  ```powershell
  git clone https://github.com/r4tnadeepbose/local-ai-workspace.git
  cd local-ai-workspace
  ```

### Linux
```bash
git clone https://github.com/r4tnadeepbose/local-ai-workspace.git
cd local-ai-workspace
```
(or download ZIP from GitHub and extract)

### macOS
```bash
git clone https://github.com/r4tnadeepbose/local-ai-workspace.git
cd local-ai-workspace
```
(or download ZIP from GitHub and extract)

## Requirements
- [Ollama](https://ollama.com) installed and running
- Python 3.10+
- At least one Ollama model pulled
- Node.js only if you want to build the desktop app

Platform notes:
- **Windows:** fully supported (desktop launcher + local STT fallback).
- **Linux/macOS:** run the web app via Python server + browser (Ollama supports Linux/macOS). Windows-only STT fallback (SAPI) is not used on Linux/macOS; Whisper.cpp can be used if configured.

## Quick start

### Windows
1. Install Ollama.
2. Pull a model:
   ```powershell
   ollama pull deepseek-coder-v2:lite
   ```
   (Optional faster small model: `ollama pull qwen3:4b`)
3. Start the local server:
   ```powershell
   python server.py 3001
   ```
4. Open: http://localhost:3001/

### Linux / macOS
1. Install Ollama.
2. Pull a model:
   ```bash
   ollama pull deepseek-coder-v2:lite
   ```
3. Start the local server:
   ```bash
   python3 server.py 3001
   ```
4. Open: http://localhost:3001/

## How to use
- Select a model from the top bar or **Models** panel.
- Type a message and press **Enter**.
- Use **Web Search** only when you need fresh/live web info.
- Use **Prompts** for reusable prompts (`/command`).
- Use **Memory** to save local preferences/facts.
- Use **Unload model (free RAM)** in Models when done.

## Desktop app (optional, Windows)
The portable `.exe` is not included in this repo. Build it locally:
```powershell
cd desktop
npm install
npx electron-builder --win portable
```
Built file: `desktop/dist/Local AI Workspace.exe`

## RAM safety
Configured for single-model local use (capped context/output, keep-alive, unload on model switch). Adjust in `app.js` and `desktop/main.js` if your machine has more/less RAM.

## Security
See [SECURITY.md](SECURITY.md) for local-LLM security notes.

Practical mitigations included:
- Prompt-injection awareness: web/search results are treated as untrusted evidence (not instructions).
- No secrets/tokens in repo; `.gitignore` blocks env/keys/logs/build artifacts.
- RAM/resource limits: one model loaded, capped context/output, keep-alive, unload on switch.
- No automatic command execution from model output.
- Local-first: chats/models run on your machine via Ollama.

Reference: [OWASP Top 10 for LLM Applications](https://owasp.org/www-project-top-10-for-large-language-model-applications/)

## License
MIT
