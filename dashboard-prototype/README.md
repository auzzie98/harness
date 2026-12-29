# Harness — Pre-launch Configuration Dashboard

A dark React + Tailwind CSS dashboard for configuring a Harness launch before a session starts.

## Run

```bash
cd dashboard-prototype
npm install
npm run dev      # http://127.0.0.1:5173, live repo
npm run build    # production bundle in dist/
npm run preview  # serve the build, live repo
```

Serving `dist/` with any other static server gives **Preview mode**: defaults from `src/data.js`, nothing read or written.

## Config API (`server/configApi.js`)

Mounted by the Vite dev and preview servers. Loopback, same-origin requests only.

- `GET /api/config` → `{ workspace, platform, interface, agents[], skills[], model, providerID, serverUrl, mcp[] }`
- `POST /api/config` (JSON, changed fields only) → the refreshed config, or `{ error }`:
  `{ agents: [{ id, temperature?, maxTokens?, tools?, skills? }], model?, interface?: "cli"|"frontend" }`

Writes keep markdown bodies and JSONC comments. `*.env` deny rules are preserved; `subagent` and
resource-scoped allow lists are never edited. Server URL and MCP servers are read-only.

Read-only roles (reviewer, chief-of-staff, dual-chief, researcher, prompter, session-trace) cannot be granted
shell, edit, or web tools. Removing one of their existing grants can only be undone in the agent file.

## Interface setting

Change it in `harness settings` or with the Interface control here. `cli` is the default. With `frontend`,
plain `harness` starts this dashboard; Ctrl+C returns to the CLI menu, and the CLI is used if npm or the
installed packages are missing.

## Launch command

The footer builds `harness --dir <path> --stack <solo|dual|team> [overrides] <local|api|cloud>`.
Stack and mode are passed on the command line and are not saved.
