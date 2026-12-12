import { fileURLToPath } from 'node:url'
import { defineConfig } from 'vitest/config'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'
import { loadEnv } from 'vite'
import { isPrivilegedSupabaseKey } from './src/lib/supabase-key'
import { devOcr } from './dev-ocr'
import { localInvestigation } from './dev-local-investigation'

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), 'VITE_')
  if ([env.VITE_SUPABASE_PUBLISHABLE_KEY, env.VITE_SUPABASE_ANON_KEY].some((key) => key && isPrivilegedSupabaseKey(key))) {
    throw new Error('Supabase settings must use a publishable or anonymous key. Remove the privileged key from the frontend environment.')
  }
  return {
    plugins: [
      react(),
      localInvestigation(mode),
      tailwindcss(),
      devOcr(mode, env.VITE_SUPABASE_URL, env.VITE_SUPABASE_PUBLISHABLE_KEY?.trim() || env.VITE_SUPABASE_ANON_KEY),
    ],
    resolve: { alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) } },
    test: { include: ['src/**/*.test.ts'] },
  }
})
