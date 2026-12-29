// Preview-mode defaults mirroring opencode.jsonc + .opencode/agents/*.md.
// Live values come from /api/config (server/configApi.js) when it is available.

export const STACKS = [
  {
    id: 'solo',
    name: 'Solo',
    tagline: 'One full-access engineer',
    description: 'Plans, researches, implements, and verifies end-to-end. Single local slot for maximum context.',
    icon: 'zap',
    agents: ['solo'],
    apiAgents: ['solo'],
    startAgent: 'solo',
    slots: '1 slot',
    accent: '#fbbf7a',
  },
  {
    id: 'dual',
    name: 'Dual',
    tagline: 'Chief + worker',
    description: 'Dual Chief scopes & verifies read-only; worker executes edits, shell commands, and web lookup.',
    icon: 'split',
    agents: ['dual-chief', 'worker'],
    apiAgents: ['worker'],
    startAgent: 'dual-chief',
    slots: '2 slots',
    accent: '#4ade9d',
  },
  {
    id: 'team',
    name: 'Full Team',
    tagline: 'Specialist chain',
    description: 'Chief of Staff coordinates Prompter, Developers, Reviewer, Researcher, and Writer on the single local server.',
    icon: 'users',
    agents: ['prompter', 'chief-of-staff', 'developer', 'reviewer', 'researcher', 'writer'],
    apiAgents: ['developer'],
    slots: '2 slots',
    accent: '#8b9bff',
  },
]

export const TOOLS = [
  { id: 'read', label: 'read', group: 'core' },
  { id: 'glob', label: 'glob', group: 'core' },
  { id: 'grep', label: 'grep', group: 'core' },
  { id: 'shell', label: 'shell', group: 'core' },
  { id: 'edit', label: 'edit', group: 'core' },
  { id: 'question', label: 'question', group: 'core' },
  { id: 'websearch', label: 'websearch', group: 'web' },
  { id: 'webfetch', label: 'webfetch', group: 'web' },
  { id: 'duckduckgo_*', label: 'duckduckgo_*', group: 'mcp' },
  { id: 'fetch_*', label: 'fetch_*', group: 'mcp' },
  // Allowed per target agent, so it is shown but never toggled from here.
  { id: 'subagent', label: 'subagent', group: 'core', locked: true },
]

// Role boundary, enforced by server/configApi.js: these roles can never be granted these tools from the UI.
export const READ_ONLY_ROLES = ['reviewer', 'chief-of-staff', 'dual-chief', 'researcher', 'prompter', 'session-trace']
export const PRIVILEGED_TOOLS = ['shell', 'edit', 'websearch', 'webfetch', 'duckduckgo_*', 'fetch_*']

export const SKILLS = [
  'chief-delegation',
  'code-review-audit',
  'dev-implementation',
  'document-generation',
  'dual-verification',
  'dual-worker',
  'prompt-drafting',
  'session-trace-review',
  'solo-execution',
  'web-research',
]

export const PROVIDERS = [
  { id: 'local', label: 'Local', hint: 'llama.cpp · 127.0.0.1:8080' },
  { id: 'api', label: 'API', hint: 'Hybrid: saved API profile + local team' },
  { id: 'cloud', label: 'Cloud', hint: 'Every agent on a saved API profile' },
]

export const DEFAULT_CONFIG = {
  model: 'qwen4-35b',
  serverUrl: 'http://127.0.0.1:8080/v1',
  mcp: [
    {
      id: 'duckduckgo',
      type: 'local',
      command: 'uvx --with duckduckgo-mcp-server[browser] duckduckgo-mcp-server',
    },
    { id: 'fetch', type: 'local', command: 'uvx mcp-server-fetch' },
  ],
}

const agent = (id, name, role, temperature, maxTokens, tools, skills, description, scopedTools = []) => ({
  id,
  name,
  role,
  file: `.opencode/agents/${id}.md`,
  temperature,
  maxTokens,
  tools: tools.split(' '),
  scopedTools,
  skills: skills.split(' '),
  description,
})

export const INITIAL_AGENTS = [
  agent('prompter', 'Prompter', 'Executive brief drafter', 0.3, 4096, 'read glob grep question', 'prompt-drafting',
    'Drafts executive delegation briefs. Never audits code or implements fixes.'),
  agent('chief-of-staff', 'Chief of Staff', 'Coordinator · delegation & synthesis', 0.4, 4096,
    'read glob grep edit question subagent', 'chief-delegation',
    'Scopes work, delegates to specialists, and synthesizes results. Never audits or edits production code.',
    ['edit', 'subagent']),
  agent('developer', 'Developer', 'Implementation specialist', 0.6, 8192, 'read glob grep shell edit', 'dev-implementation',
    'Implements the smallest coherent diff inside assigned target paths and reports verification.'),
  agent('reviewer', 'Reviewer', 'Read-only code audit', 0.2, 4096, 'read glob grep', 'code-review-audit',
    'Fresh read-only review of diffs against verification, dataflow, and anti-loop checklists.'),
  agent('researcher', 'Researcher', 'Web & docs research', 0.5, 8192, 'read glob grep webfetch duckduckgo_* fetch_*',
    'web-research', 'Answers scoped research questions using keyless duckduckgo/fetch MCP tools and read-only repo tools.'),
  agent('writer', 'Writer', 'Formatted PDF / Word document generation', 0.4, 8192, 'read glob grep shell edit', 'document-generation',
    'Produces formatted Word (.docx) and PDF documents with pandoc, Typst, and python-docx.', ['shell']),
  agent('solo', 'Solo', 'Full-access engineer', 0.4, 8192,
    'read glob grep shell edit question webfetch duckduckgo_* fetch_*',
    'solo-execution dev-implementation code-review-audit web-research',
    'Plans, researches, implements, and verifies end-to-end with all tools (env files stay denied).'),
  agent('dual-chief', 'Dual Chief', 'Scopes & verifies read-only', 0.3, 4096, 'read glob grep edit question subagent',
    'dual-verification code-review-audit',
    'Read-only coordinator that scopes tasks, delegates to Worker, and verifies changed files.', ['edit', 'subagent']),
  agent('worker', 'Worker', 'Execution specialist', 0.5, 8192, 'read glob grep shell edit webfetch duckduckgo_* fetch_*',
    'dual-worker dev-implementation web-research', 'Executes edits, shell commands, and web lookup.'),
]
