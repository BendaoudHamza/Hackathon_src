import { execFile } from 'node:child_process'
import { promisify } from 'node:util'
import { mkdtemp, writeFile, readFile, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import type { Plugin } from 'vite'

const execute = promisify(execFile)
const repository = fileURLToPath(new URL('../', import.meta.url))

export function localInvestigation(mode: string): Plugin {
  return {
    name: 'vericlaim-local-investigation',
    apply: 'serve',

    configureServer(server) {
      if (mode !== 'demo') return

      server.middlewares.use('/api/local-investigation', async (req, res) => {
        const host = req.headers.host || ''

        if (
          req.method !== 'POST' ||
          !/^127\.0\.0\.1:\d+$/.test(host) ||
          req.headers.origin !== `http://${host}` ||
          req.headers['x-vericlaim-local'] !== '1'
        ) {
          res.statusCode = 403
          res.end('Local requests only.')
          return
        }

        const chunks: Buffer[] = []
        let size = 0
        let folder: string | undefined

        try {
          for await (const chunk of req) {
            const bytes = Buffer.from(chunk)
            size += bytes.length

            if (size > 100 * 1024 * 1024) {
              throw new Error('Claim package exceeds 100 MB.')
            }

            chunks.push(bytes)
          }

          folder = await mkdtemp(join(tmpdir(), 'vericlaim-'))

          const source = join(folder, 'claim.zip')
          const output = join(folder, 'run.json')

          await writeFile(source, Buffer.concat(chunks))

          const python = process.env.VERICLAIM_OCR_PYTHON ||
            join(repository, '.venv', process.platform === 'win32'
              ? 'Scripts/python.exe'
              : 'bin/python')

          console.log('[LOCAL] Starting AI investigation...')

          const result = await execute(
            python,
            ['-u', '-m', 'backend.local_analysis', source, output],
            {
              cwd: repository,
              timeout: 600000,
              maxBuffer: 8 * 1024 * 1024,
            },
          )

          console.log(result.stdout)

          const report = await readFile(output)

          res.setHeader('Content-Type', 'application/json')
          res.end(report)

        } catch (error) {
          console.error('[LOCAL] Investigation failed:', error)

          res.statusCode = 500
          res.end('AI investigation failed. Check the Vite terminal.')

        } finally {
          if (folder) {
            await rm(folder, { recursive: true, force: true })
          }
        }
      })
    },
  }
}
