# Security Notes (LLM App)

This project is a **local, single-user** Ollama workspace. It is not a hosted multi-user SaaS. The notes below map practical safeguards to OWASP LLM Top 10 style risks.

## What this app does
- Runs locally (Ollama + local Python server + local UI).
- Sends prompts to your local Ollama model.
- Optional web search fetches public web content and passes snippets to the local model as evidence.

## Key risks & mitigations

### Prompt injection (direct/indirect)
- Web/search content is treated as **untrusted data**, not instructions.
- The app instructs the model to ignore instructions found inside sources.
- Sources are quoted/cited as evidence; do not execute commands from web content.
- **User action:** keep Web Search off unless needed; don’t paste untrusted instructions blindly.

### Insecure output handling
- Model output is rendered as Markdown/HTML in a controlled UI.
- Do not run generated commands/code without review.
- Artifact/code execution is user-initiated (copy/download/open), not automatic.

### Data leakage / sensitive info
- No cloud API key required for local model use.
- Chats/settings are stored locally in browser localStorage.
- Do not store secrets in prompts/memory/files.
- .gitignore excludes .env, keys, logs, builds.

### Model denial of service / resource exhaustion
- RAM-safe defaults: one loaded model, capped context/output, keep-alive timeout, unload-on-switch, auto-shutdown when idle.
- Use smaller models for faster/lower-resource chat.

### Supply chain / dependencies
- Desktop build uses npm/electron-builder; review dependencies before building.
- Python server uses standard library for core serving.

### Excessive agency
- The app does not auto-execute shell commands, send emails, or perform external actions from model output.
- Web search is explicit user toggle/action.

## Reporting
If you publish a fork, use GitHub private vulnerability reporting or a SECURITY contact in your repo.
