# Additional Antigravity accounts for OpenClaw

This owner-operated Linux CLI adds distinct, normally authorized Antigravity accounts to one Gateway. Each profile has separate login files, a local bridge endpoint and an explicitly selectable provider/model. The tool does not copy credentials, rotate accounts, bypass limits or grant model access. The existing provider and default remain unchanged when adding an account.

## Install

Requires systemd, a dedicated non-root OpenClaw OS user with a home under `/home`, Node.js 22+ at `/opt/node/bin/node`, OpenClaw at `/opt/node/bin/openclaw`, official Antigravity CLI at `/opt/agy/bin/agy` and this repository's portable bridge. Adapt the installation paths to your host; do not copy any account's authentication files. Place binaries and source in root-owned directories not writable by the Gateway user.

From the root of the cloned repository, as root:

```sh
install -d -o root -g root -m 755 /opt/openclaw-antigravity-bridge /opt/openclaw-agy-accounts
install -o root -g root -m 644 bridge.cjs /opt/openclaw-antigravity-bridge/bridge.cjs
install -o root -g root -m 755 account-manager/account-manager.cjs /opt/openclaw-agy-accounts/account-manager.cjs
ln -s /opt/openclaw-agy-accounts/account-manager.cjs /usr/local/bin/oc-agy-accounts
```

## Add and select accounts

Open an interactive root terminal on the Gateway host (or enter its container). Replace `openclaw` with the actual dedicated OS user. The official CLI prints a login URL, then asks for the authorization code. The account holder completes Google sign-in in their browser and enters the code privately in this terminal. Do not copy passwords, verification codes or OAuth tokens into chat or public web forms.

```sh
oc-agy-accounts --user openclaw add personal
oc-agy-accounts --user openclaw add work
oc-agy-accounts --user openclaw list
```

If a login is interrupted, retry with `login` rather than `add`. If login completed but registration failed, retry `register`:

```sh
oc-agy-accounts --user openclaw login personal
oc-agy-accounts --user openclaw register personal
```

Provider IDs are `antigravity-<label>`; models are shown as `<model> (<label>)` in the OpenClaw model picker. Each label is 1–32 lowercase ASCII letters, digits or hyphens, beginning with a letter and ending with a letter/digit. The label `bridge` is reserved for the original provider.

Registration does not select a default or restart the Gateway. Refresh the model picker. On a new Gateway where no usable model is selected, or if you explicitly want to change the default:

```sh
oc-agy-accounts --user openclaw default personal gemini-4-neon
```

This explicit operation clears the fallback list rather than silently switching between accounts. Provider model IDs and access depend on your account and the upstream CLI.

## Security and safety

- One root-managed profile directory, one protected key, and one loopback-only systemd bridge (ports 18810–18889) per account.
- The manager verifies `agy login --status` for the individual profile, checks the authenticated model endpoint, validates the configuration, backs up the old user configuration (mode 0600), and atomically replaces it.
- Profiles under one OS user are not a security boundary between mutually untrusted people. For separate people, deploy separate Gateways with separate OS users or containers and network isolation.
- Do not expose this root CLI, bridge ports, private profiles or OAuth flow through a public web interface. Manage resource use: the number of registered profiles is limited by the port range and actual host memory. No automatic account rotation or quota failover is implemented.
- The existing config is preserved until the new config passes validation. A Gateway restart may be needed if provider settings do not hot-reload; check active sessions before restarting. The CLI has no bulk delete, logout-all or automatic credential transfer action.

## Tests

Run `npm test` from the repository root. Ten additional offline account-manager tests cover safe labels, injection, additive registration, duplicate provider protection, independent profile paths/keys/ports, rejection of malformed config, and explicit default/fallback behavior. A schema fixture was checked against OpenClaw 2026.12.22, and the official CLI 1.6.4 reported an isolated empty HOME as not signed in. No real OAuth exchange is performed by these tests. Every account must be authorized normally.
