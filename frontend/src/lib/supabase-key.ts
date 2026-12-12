export function isPrivilegedSupabaseKey(key: string) {
  if (key.trim().startsWith('sb_secret_')) return true
  try {
    const body = key.split('.')[1]
    if (!body) return false
    return JSON.parse(atob(body.replaceAll('-', '+').replaceAll('_', '/'))).role === 'service_role'
  } catch {
    return false
  }
}
