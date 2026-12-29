import { fileURLToPath } from 'node:url'
import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'
import { configApi } from './server/configApi.js'

const repoRoot = fileURLToPath(new URL('..', import.meta.url)).replace(/[\\/]$/, '')

export default defineConfig({
  plugins: [react(), tailwindcss(), configApi(repoRoot)],
  // The config API can edit agent permissions, so never listen beyond this machine by default.
  server: { host: '127.0.0.1' },
  preview: { host: '127.0.0.1' },
})
