# Optional ComfyUI MCP integration

Generate images with a local ComfyUI GPU host and return the PNG to the **invoking OpenClaw instance**. This optional module is independent of the Antigravity text bridge. It does not configure or use Google credentials, and does not transmit images to a cloud image-generation service.

The broker exposes only authenticated HTTPS `GET /health` and `POST /v1/generate`. It builds fixed FLUX.2 Klein or RealVisXL workflows itself; callers cannot submit a graph, use ComfyUI's queue/history/view/upload endpoints, read files on the GPU machine, or access another tenant's workspace.

## Requirements

- Windows GPU host with NVIDIA GPU, `nvidia-smi`, Python 3.10+ and Pillow. Use a dedicated, unprivileged service identity which can access the ComfyUI input/output folders and the broker's private config, ledger and TLS files. A Linux GPU host may work but was not the deployment target.
- Recent ComfyUI with client-specified UUID `prompt_id`, targeted `/interrupt` and scoped `/history` deletion. **Bind its native API to loopback only** (the broker always connects to `127.0.0.1`); do not expose port 8188 to tenants or the public.
- Install compatible model files yourself: `flux-2-klein-4b-fp8.safetensors`, `qwen_3_4b.safetensors`, `flux2-vae.safetensors`, and optionally `RealVisXL_V5.0_fp16.safetensors`. The built-in nodes used by those models must be present. Model weights are not included; respect the relevant licenses. Basenames can be configured under `models` with the same model types.
- Linux OpenClaw client: Node.js 20+ (tested with recent Node versions), local state directory, and an independent credential for each instance.

## Secure setup

Nothing opens a firewall, installs a task/service, or changes OpenClaw automatically. Review the examples before running.

1. Keep ComfyUI listening locally (e.g. `--listen 127.0.0.1 --port 8188`). Do not enable untrusted custom nodes.
2. On the GPU host, create a private directory outside the ComfyUI tree. Grant access only to the broker service identity and trusted operators. Install Pillow in the Python runtime used for the broker (`python -m pip install Pillow`).
3. Generate an independent random 256-bit bearer token per tenant and store each in its own protected **file**, not in this repository or command-line arguments. For example, from a private operator terminal:
   ```text
   python -c "import secrets; from pathlib import Path; Path('tenant-a.key').write_text(secrets.token_hex(32), encoding='ascii')"
   ```
   Never reuse a gateway, OAuth, or TLS key as a token.
4. Create a TLS server certificate matching the broker's exact HTTPS hostname/IP (include the appropriate Subject Alternative Name), signed by your trusted private CA or a pinned self-signed certificate. Keep the private key on the server. Copy only the CA certificate or pinned server certificate to each client. TLS verification is mandatory; do not use insecure HTTP or disable certificate checks.
5. Copy `broker-config.example.json` into your private directory and replace all placeholder paths/IPs. Use an **exact private or loopback IPv4 address**, not a wildcard/public listener. Configure a distinct source IP, random token file, and namespace beginning `OpenClawBroker-` for each tenant. Stable addresses/reservations are required. The source IP seen by the broker must match that tenant; NAT or a shared reverse proxy collapses this identity and is unsupported. Forwarded-IP headers are ignored. Do not expose this service publicly. Restrict its firewall to the explicitly authorized source addresses and port.
6. Start the broker with its absolute config path:
   ```text
   python broker.py --config "<absolute-private-broker-config.json>"
   ```
   Or set `COMFY_BROKER_CONFIG`. Configure your platform's service manager/scheduled task to use the same limited identity and restart on failure.
7. For each independent Linux OpenClaw instance, copy `mcp.cjs` to an operator-owned directory (read-only to the agent), along with **only that instance's token file** and the pinned certificate. Copy `client-config.example.json` to a private, operator-owned config file; point `state_dir` at that instance's real OpenClaw state directory. Use restrictive file permissions (e.g. token 0600 or 0640 limited to its one service group). Do not share a filesystem or credentials between users.

Register the MCP server in each instance with a timeout long enough for local generation:

```json
{
  "mcp": {
    "servers": {
      "azrail-comfy": {
        "command": "/absolute/path/to/node",
        "args": ["/absolute/operator/path/mcp.cjs", "--config", "/absolute/private/client-config.json"],
        "toolFilter": {"include": ["generate_local_image"]},
        "requestTimeoutMs": 780000
      }
    }
  }
}
```

The client also accepts `COMFY_MCP_CONFIG`. Merge the single server into your existing OpenClaw config rather than replacing other settings. If using a minimal profile, permit only the necessary MCP tool surface for this server (OpenClaw versions using `bundle-mcp` may require that additional group; check that no unrelated MCP servers become accessible). Keep runtime/shell/filesystem privileges disabled when not needed. Allow a full agent turn of at least 900 seconds for model calls plus GPU generation; do not impose a shorter tool timeout than the MCP server request timeout. Use the normal OpenClaw config validation/hot reload workflow.

## Usage and safety

The tool accepts prompt, model (`flux` default or `realvisxl`), width/height (256–1024 pixels), optional negative prompt, and up to two explicitly selected reference images. With references the fixed FLUX workflow handles reference conditioning and chooses dimensions from the scaled first reference. Reference files are limited to 10 MiB each and 20 megapixels before decoding, verified/re-encoded as RGB PNG by the broker.

The client accepts explicit `media://inbound/<id>`, canonical absolute/file-URI paths, OpenClaw's staged turn-input paths, and unambiguous exact relative names in that instance's own workspace/inbound folders. It never searches private histories, recursively looks for a filename, accepts arbitrary absolute paths, or follows symlinks out of the selected roots. Ambiguous names fail closed. Only use references the user explicitly supplied/selected; the operator must isolate separate OpenClaw users in separate OS/service boundaries. This module does not enforce per-chat ACLs within one shared state directory.

Generated PNGs are saved to the invoking OpenClaw workspace (default `Comfy-Image-Results`), and the tool returns a local path, optional JPEG preview, and a standalone `MEDIA:` line for the model to attach. It never returns links to the private ComfyUI API.

There is one shared GPU job at a time and at most one queued/running request per tenant. A second request for the same tenant is rejected rather than duplicating generation. A different tenant can wait in a bounded queue (up to 120 seconds total queue admission). GPU generation has a 480-second bound, HTTPS client timeout 720 seconds, and recommended MCP timeout 780 seconds. There is no artificial post-job cooldown. Before starting and while running, temperature/RAM are checked; the broker fails closed on sensor errors, requires GPU <67°C at start and <73°C while working, and at least 3 GiB available RAM. GPU limits do not force any particular hardware temperature or guarantee all jobs complete. It never cancels another tenant's job or globally interrupts ComfyUI.

ComfyUI necessarily needs temporary input/output files and a job history while a workflow runs. The broker assigns every job a random UUID and a dedicated tenant namespace, then downloads and deletes **only** that job's own input/output/history before responding. An operator-only metadata ledger permits cleanup after a crash or interruption; it does not store prompts or image content. If cleanup cannot be confirmed, new generation is refused until recovery can safely finish. Existing files or unknown job records are never swept. A trusted GPU-host administrator can still see the shared process and in-flight artifacts, and the module cannot guarantee that ComfyUI, other host software or backups do not log/cache data. Do not use shared GPUs for mutually untrusted administrators or highly sensitive images.

## Offline tests

In this directory:
```text
python -m py_compile broker.py test_broker.py
python test_broker.py
node --check mcp.cjs
node --test mcp.test.cjs
```

The tests use ephemeral fake config files and simulated backend/thermal probes. They check configuration rejection, exact source identities, one job per tenant, bounded queue waits, no permanent cooldown, timeout cleanup, and confinement/ambiguity/traversal/symlink rejection for attachment references. They do not download models, generate real images, send user content, or open a public port. Test the actual TLS connection, local model availability, and media attachment behavior on your own deployment before making it available to users.

**License:** included under the repository's existing license. This is an optional unofficial integration; it is not affiliated with OpenClaw, ComfyUI or the model vendors.
