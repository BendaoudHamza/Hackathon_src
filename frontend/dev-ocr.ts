import { spawn } from 'node:child_process'
import { existsSync } from 'node:fs'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { loadEnv, type Plugin } from 'vite'

const repository = fileURLToPath(new URL('../', import.meta.url))
const environment = join(repository, '.venv')
const windows = process.platform === 'win32'

export function devOcr(mode: string, frontendUrl?: string, frontendKey?: string): Plugin {
  return {
    name: 'vericlaim-dev-ocr',
    apply: 'serve',
    configureServer(server) {
      const http = server.httpServer
      const url = frontendUrl?.trim().replace(/\/+$/, '')
      if (!http || !url || !frontendKey?.trim() || mode === 'demo' || mode === 'test' ||
          process.env.VERICLAIM_SKIP_OCR === '1') return

      http.once('listening', () => {
        const logger = server.config.logger
        const backend = loadEnv(mode, repository, 'SUPABASE_')
        const backendUrl = backend.SUPABASE_URL?.trim().replace(/\/+$/, '')
        const secret = backend.SUPABASE_SECRET_KEY?.trim() || backend.SUPABASE_SERVICE_ROLE_KEY?.trim()
        if (backendUrl && backendUrl !== url) {
          logger.warn('[OCR] The worker and frontend need the same Supabase URL. Check the root .env and frontend/.env.local.')
          return
        }
        if (!secret) {
          logger.info('[OCR] Saved evidence is available after sign-in. To process new claims here, configure SUPABASE_SECRET_KEY in the root .env or run a worker for this project elsewhere.')
          return
        }

        const localPython = join(environment, windows ? 'Scripts/python.exe' : 'bin/python')
        const configuredPython = process.env.VERICLAIM_OCR_PYTHON?.trim()
        const python = configuredPython || (existsSync(localPython) ? localPython : null)
        const command = python || (windows ? 'py' : 'python3')
        const launcherArgs = !python && windows ? ['-3.12'] : []
        const modelCache = join(environment, 'ocr-models')
        const child = spawn(command, [...launcherArgs, '-u', '-m', 'backend.evidence_worker', '--stop-on-stdin-close'], {
          cwd: repository,
          env: {
            ...process.env,
            SUPABASE_URL: url,
            SUPABASE_SECRET_KEY: secret,
            PADDLE_PDX_CACHE_HOME: process.env.PADDLE_PDX_CACHE_HOME || (existsSync(modelCache) ? modelCache : undefined),
          },
          stdio: ['pipe', 'inherit', 'inherit'],
          windowsHide: true,
        })
        const help = 'Set up Python 3.12 and the OCR requirements. See frontend/docs/local-evidence.md.'
        let stopping = false
        child.stdin.on('error', () => {
          // An exited worker can close its input before Vite closes the server.
        })
        child.once('error', () => logger.warn('[OCR] Could not start Python. ' + help))
        child.once('exit', (code, signal) => {
          if (!stopping) logger.warn(`[OCR] Worker stopped (${code ?? signal}). ${help}`)
        })
        http.once('close', () => {
          stopping = true
          child.stdin.end()
        })
      })
    },
  }
}
