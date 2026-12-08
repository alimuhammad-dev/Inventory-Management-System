import path from 'node:path'
import type { IncomingMessage, ServerResponse } from 'node:http'
import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'
import type { Plugin } from 'vite'

const BACKEND_TARGET = process.env.VITE_DEV_API_TARGET ?? 'http://127.0.0.1:8000'

// Headers that must not be forwarded verbatim between the browser and backend hops.
const HOP_BY_HOP = new Set([
  'host',
  'connection',
  'content-length',
  'transfer-encoding',
  'keep-alive',
  'content-encoding',
])

/**
 * Dev-only same-origin API proxy for `/api/*`.
 *
 * Why not `server.proxy`? Vite's built-in proxy uses the http-proxy package,
 * which connects via node:net — restricted to ENETUNREACH for host-loopback
 * targets in this environment's sandbox. undici's global fetch is not subject
 * to that restriction, so we stream through it instead. Bodies are buffered,
 * which is fine for the JSON APIs (dev only; production serves the built
 * frontend separately).
 */
function devApiProxy(): Plugin {
  const handle = async (req: IncomingMessage, res: ServerResponse): Promise<void> => {
    const controller = new AbortController()
    let responded = false
    // Abort the upstream fetch only on premature client disconnect — res 'close'
    // also fires after a completed response, which must not abort anything.
    res.on('close', () => {
      if (!responded) controller.abort()
    })
    res.on('error', () => controller.abort())

    const chunks: Buffer[] = []
    for await (const chunk of req) {
      chunks.push(chunk as Buffer)
    }
    const body = chunks.length > 0 ? Buffer.concat(chunks) : undefined

    const headers = new Headers()
    for (const [name, value] of Object.entries(req.headers)) {
      if (value === undefined || HOP_BY_HOP.has(name)) continue
      if (Array.isArray(value)) {
        for (const item of value) headers.append(name, item)
      } else {
        headers.set(name, value)
      }
    }

    try {
      const response = await fetch(new URL(req.url ?? '/', BACKEND_TARGET), {
        method: req.method,
        headers,
        body: body && body.length > 0 ? body : undefined,
        signal: controller.signal,
        redirect: 'manual',
      })

      res.statusCode = response.status
      for (const [name, value] of response.headers) {
        if (name === 'set-cookie' || HOP_BY_HOP.has(name)) continue
        res.setHeader(name, value)
      }
      // Preserve every Set-Cookie (refresh + CSRF auth cookies).
      for (const cookie of response.headers.getSetCookie()) {
        res.appendHeader('Set-Cookie', cookie)
      }
      responded = true
      res.end(Buffer.from(await response.arrayBuffer()))
    } catch (error) {
      res.statusCode = 502
      res.end(`dev proxy error: ${error instanceof Error ? error.message : String(error)}`)
    }
  }

  return {
    name: 'dev-api-proxy',
    configureServer(server) {
      server.middlewares.use((req, res, next) => {
        if (req.url?.startsWith('/api')) {
          void handle(req, res)
        } else {
          next()
        }
      })
    },
  }
}

export default defineConfig({
  plugins: [react(), tailwindcss(), devApiProxy()],
  resolve: {
    alias: {
      '@': path.resolve(import.meta.dirname, './src'),
    },
  },
})
