# OpenClaw Antigravity Bridge

A small, dependency-free Node.js HTTP adapter that translates OpenAI-compatible chat-completion requests into the official Antigravity Agent Client Protocol (ACP). Use it with OpenClaw or another compatible local client.

## Requirements

- Linux, Node.js 22+
- The official Antigravity CLI (`agy`), authenticated normally under the same OS user who runs the bridge
- Access to the selected model under that account; availability and quotas are determined by Google and the model provider

This project is unofficial and is not affiliated with OpenClaw, Google or model providers. It does not provide accounts, credentials, elevated access, free quota or access to unavailable models.

## Quick start

```sh
git clone https://github.com/AzrailVOI/openclaw-antigravity-bridge.git
cd openclaw-antigravity-bridge
npm test
umask 077
mkdir -p "$HOME/.config/openclaw-antigravity-bridge"
node -e 'process.stdout.write(require("node:crypto").randomBytes(32).toString("hex"))' > "$HOME/.config/openclaw-antigravity-bridge/key"
npm start
```

OpenClaw provider example (merge into your own configuration, replacing the placeholder with your locally generated bridge key; never commit the resulting config):

```json
{
  "models": {
    "providers": {
      "antigravity-bridge": {
        "baseUrl": "http://127.0.0.1:18800/v1",
        "apiKey": "REPLACE_WITH_YOUR_LOCAL_BRIDGE_KEY",
        "api": "openai-completions",
        "models": [
          {
            "id": "gemini-4-neon",
            "name": "Gemini Neon (Antigravity)",
            "reasoning": false,
            "input": ["text", "image"],
            "contextWindow": 65536,
            "maxTokens": 8192
          }
        ]
      }
    }
  },
  "agents": {
    "defaults": {
      "model": {"primary": "antigravity-bridge/gemini-4-neon"}
    }
  }
}
```

The example model ID and limits are client configuration, not a guarantee of upstream availability. The bridge supports the catalog in `bridge.cjs`; the official CLI still validates model access. Set OpenClaw's thinking mode to off for this provider. Other OpenAI-style clients can use the same local base URL and bearer key.

## Settings

| Environment variable | Default |
| --- | --- |
| AGY_HOME | OS user's home |
| AGY_LOGIN_DIR | `$HOME/.gemini/antigravity-cli` |
| AGY_BIN | `$HOME/.local/bin/agy` |
| AGY_BRIDGE_KEY_FILE | `$HOME/.config/openclaw-antigravity-bridge/key` |
| AGY_BRIDGE_PORT | 18800 |

Use the included systemd example with paths adjusted for your OS user. Keep the port local; do not expose it directly on the Internet.

## API and design

- `GET /v1/models` and `POST /v1/chat/completions`, authenticated with `Authorization: Bearer <key>`.
- One isolated ACP session per completion and one concurrent completion; additional completions receive HTTP 429.
- The CLI reuses the same user's existing authenticated session through temporary symlinks to its official account files. No tokens are copied into the repository.
- Native ACP tools, filesystem and terminal requests are denied. Function calls are proposals translated back to the caller, which must enforce its own tool permissions and validate arguments; the bridge does not execute them.
- Embedded image data URLs (PNG, JPEG, WebP, GIF) are accepted; external image URLs are not fetched. Image generation itself is not part of this adapter.
- Text replies and tool calls support OpenAI-compatible JSON and SSE framing; SSE is emitted after the model returns, not live token-by-token.
- Native tool permission and API response handling are defensive, not a substitute for OS-level isolation. Run with an unprivileged user. Clients must treat model output as untrusted.

## Tests and compatibility

`npm test` exercises request and response translation, tool allowlisting, image validation, authenticated key comparison and SSE syntax without contacting Google. Live deployment was verified with Antigravity CLI 1.6.4 and OpenClaw 2026.12.22; upstream protocol and model availability can change. Reference images and all model variants have not been independently end-to-end tested. This repository contains the portable adapter, not provider software, production credentials, or private server configurations. The optional ComfyUI integration is documented below.

## Multiple Antigravity accounts

The optional [account manager](account-manager/README.md) lets a Gateway administrator independently authorize several Google accounts through the official CLI and select their respective providers in OpenClaw. It adds ten offline tests, preserves the existing default during registration, and never automatically rotates accounts. Use separate Gateways and OS identities for untrusted users.

## Optional local image generation

The [ComfyUI MCP integration](comfy-mcp/README.md) connects separately configured OpenClaw instances to a private GPU host over authenticated TLS, with a bounded queue, per-instance isolation, local reference-image handling and scoped temporary-file cleanup. Offline tests and setup are documented in the module. The MCP client returns an image preview and local attachment path; native Android delivery requires the host’s separate managed-image mechanism and is not included in this module.
