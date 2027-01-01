import { mkdtemp, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { createServer, preview } from 'vite'

// Keep the delayed-IPC suites isolated from the running desktop app and each
// other. UI_PRODUCTION exercises the exact chunks embedded by Tauri.
export async function progressiveServer() {
  const address = { host: '127.0.0.1', port: 0 }
  if (process.env.UI_PRODUCTION) return preview({ preview: address, logLevel: 'error' })
  const cacheDir = await mkdtemp(join(tmpdir(), 'stn-progressive-'))
  let server
  async function close() {
    try {
      await server?.close()
    } finally {
      await rm(cacheDir, { recursive: true, force: true })
    }
  }
  try {
    server = await createServer({ cacheDir, server: { ...address, hmr: false }, logLevel: 'error' })
    await server.listen()
    return { resolvedUrls: server.resolvedUrls, close }
  } catch (e) {
    await close()
    throw e
  }
}
