import { lazy, Suspense, useEffect, useState, type FormEvent } from 'react'
import type { Session } from '@supabase/supabase-js'
import { ArrowRight, ChevronRight, ClipboardList, Files, FilePlus2, FolderClock, LayoutGrid, LogOut, Menu, PanelLeftClose, Search, ShieldCheck, X } from 'lucide-react'
import { Link, NavLink, Navigate, Route, Routes, useLocation, useNavigate } from 'react-router-dom'
import { Button } from './components/ui/button'
import { configurationError, directAccess, openDirectAccess, store, supabase } from './store'
import { ClaimsPage } from './Claims'

const Intake = lazy(() => import('./Intake'))
const ClaimDetails = lazy(() => import('./ClaimDetails').then((module) => ({ default: module.ClaimDetails })))

function Brand() {
  return <Link to="/" className="brand" aria-label="VeriClaim dashboard"><span className="brand-icon"><ShieldCheck size={22} strokeWidth={2.1} /></span><span className="brand-name">VeriClaim</span></Link>
}

function Login({ recovery = false, session }: { recovery?: boolean; session: Session | null }) {
  const navigate = useNavigate()
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [reset, setReset] = useState(false)
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')
  const recovering = recovery && Boolean(session)

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (!supabase) return
    setBusy(true)
    setError('')
    setMessage('')
    try {
      if (recovering) {
        const { error: updateError } = await supabase.auth.updateUser({ password })
        if (updateError) throw updateError
        navigate('/', { replace: true })
      } else if (reset) {
        const { error: resetError } = await supabase.auth.resetPasswordForEmail(email.trim(), { redirectTo: `${window.location.origin}/reset-password` })
        if (resetError) throw resetError
        setMessage('If the address has an account, a password reset link will arrive shortly.')
      } else {
        const { error: signInError } = await supabase.auth.signInWithPassword({ email: email.trim(), password })
        if (signInError) throw signInError
        navigate('/', { replace: true })
      }
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Unable to complete the request.')
    } finally {
      setBusy(false)
    }
  }

  return <main className="auth-screen">
    <div className="auth-card card"><Brand />
      <h1>{recovering ? 'Choose a new password' : reset ? 'Reset your password' : 'Sign in to your workspace'}</h1>
      <p className="subtle">{recovering ? 'Use at least eight characters.' : 'Access your claims and investigation records.'}</p>
      {error && <div className="notice error" role="alert">{error}</div>}
      {message && <div className="notice" role="status">{message}</div>}
      <form onSubmit={submit} className="auth-form">
        {!recovering && <label className="field">Email address<input type="email" autoComplete="email" required value={email} onChange={(event) => setEmail(event.target.value)} /></label>}
        {(!reset || recovering) && <label className="field">{recovering ? 'New password' : 'Password'}<input type="password" required minLength={recovering ? 8 : undefined} autoComplete={recovering ? 'new-password' : 'current-password'} value={password} onChange={(event) => setPassword(event.target.value)} /></label>}
        <Button disabled={busy} type="submit">{busy ? 'Please wait…' : recovering ? 'Update password' : reset ? 'Send reset link' : 'Sign in'}<ArrowRight size={16} /></Button>
      </form>
      {!recovering && <button className="text-button" type="button" onClick={() => { setReset(!reset); setError(''); setMessage('') }}>{reset ? 'Back to sign in' : 'Forgot password?'}</button>}
    </div>
  </main>
}

const navigation = [
  { label: 'Dashboard', to: '/', icon: LayoutGrid }, { label: 'All claims', to: '/claims', icon: Files },
  { label: 'New claim', to: '/new', icon: FilePlus2 }, { label: 'Drafts', to: '/drafts', icon: FolderClock },
  { label: 'Investigations', to: '/investigations', icon: ClipboardList }, { label: 'Human review', to: '/review', icon: ShieldCheck },
]

function Shell({ session }: { session: Session | null }) {
  const { pathname } = useLocation()
  const navigate = useNavigate()
  const [collapsed, setCollapsed] = useState(() => localStorage.getItem('vericlaim.nav.collapsed') === 'true')
  const [mobileOpen, setMobileOpen] = useState(false)
  const [query, setQuery] = useState('')
  const [signOutError, setSignOutError] = useState('')
  const title = navigation.find((item) => item.to === pathname)?.label ?? (pathname.endsWith('/edit') ? 'Edit draft' : 'Claim workspace')
  const displayName = String(session?.user.user_metadata.display_name ?? session?.user.email ?? 'Demo investigator')
  const initials = displayName.split(/[\s@]+/).filter(Boolean).slice(0, 2).map((word) => word[0]?.toUpperCase()).join('')

  function search(event: FormEvent) {
    event.preventDefault()
    navigate(`/claims${query.trim() ? `?q=${encodeURIComponent(query.trim())}` : ''}`)
  }

  async function signOut() {
    const { error } = await supabase!.auth.signOut()
    if (error) setSignOutError(error.message)
  }

  return <div className={`app-shell${collapsed ? ' sidebar-small' : ''}${mobileOpen ? ' mobile-open' : ''}`}>
    <a className="skip-link" href="#workspace">Skip to content</a>
    {mobileOpen && <button aria-label="Close navigation" className="sidebar-overlay" onClick={() => setMobileOpen(false)} />}
    <aside className="sidebar" aria-label="Workspace navigation">
      <div className="sidebar-top"><Brand /><button type="button" title={collapsed ? 'Expand sidebar' : 'Collapse sidebar'} aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'} className="icon-button desktop-sidebar-toggle" onClick={() => { localStorage.setItem('vericlaim.nav.collapsed', String(!collapsed)); setCollapsed(!collapsed) }}><PanelLeftClose size={17} /></button><button type="button" title="Close navigation" aria-label="Close navigation" className="icon-button mobile-sidebar-toggle" onClick={() => setMobileOpen(false)}><X size={20} /></button></div>
      <div className="team-block"><span className="team-mark">N</span><span className="collapsed-text"><strong>NOVA</strong><small>HackShield workspace</small></span></div>
      <nav className="navigation" aria-label="Main navigation">
        <p className="nav-caption collapsed-text">Workspace</p>
        {navigation.map(({ label, to, icon: Icon }, index) => <NavLink key={to} end={to === '/claims'} to={to} title={label} onClick={() => setMobileOpen(false)} className={({ isActive }) => `nav-item${isActive ? ' active' : ''}${index === 4 ? ' section-start' : ''}`}><Icon size={18} strokeWidth={1.8} /><span className="collapsed-text">{label}</span></NavLink>)}
      </nav>
      <div className="sidebar-bottom"><span className="workspace-meta collapsed-text">AXA HackShield <span>2026</span></span><div className="profile"><span className="avatar" aria-hidden="true">{initials || 'VI'}</span><span className="collapsed-text profile-name"><strong>{displayName}</strong><small>{store.isDemo ? 'Browser-local session' : 'Investigator'}</small></span>{session && !directAccess && <button type="button" className="icon-button signout" title="Sign out" aria-label="Sign out" onClick={() => void signOut()}><LogOut size={16} /></button>}</div>{signOutError && <p className="notice error" role="alert">{signOutError}</p>}</div>
    </aside>
    <div className="app-body">
      <header className="topbar"><div className="breadcrumbs"><button type="button" className="icon-button mobile-menu" aria-label="Open navigation" onClick={() => setMobileOpen(true)}><Menu size={20} /></button><span className="crumb-root">Workspace</span><ChevronRight className="crumb-root" size={14} /><strong>{title}</strong></div><form onSubmit={search} className="global-search" role="search"><Search size={16} /><input aria-label="Search claims by ID" placeholder="Search claims…" value={query} onChange={(event) => setQuery(event.target.value)} /></form><span className="top-account avatar" title={displayName} aria-label={displayName}>{initials || 'VI'}</span></header>
      <main id="workspace" className="workspace" tabIndex={-1}>
        {store.isDemo && <div className="demo-banner" role="status"><span className="demo-dot" /> <strong>Demo mode</strong><span>Official sample cases and claims stored in this browser.</span></div>}
        <Suspense fallback={<div className="card empty-state" role="status">Loading workspace…</div>}><Routes>
          <Route path="/" element={<ClaimsPage view="dashboard" />} />
          <Route path="/claims" element={<ClaimsPage view="all" />} />
          <Route path="/drafts" element={<ClaimsPage view="drafts" />} />
          <Route path="/investigations" element={<ClaimsPage view="investigations" />} />
          <Route path="/review" element={<ClaimsPage view="review" />} />
          <Route path="/new" element={<Intake key="new-claim" />} />
          <Route path="/claims/:id/edit" element={<Intake />} />
          <Route path="/claims/:id" element={<ClaimDetails />} />
          <Route path="*" element={<div className="empty-state card"><h1>Page unavailable</h1><Button asChild><Link to="/">Return to dashboard</Link></Button></div>} />
        </Routes></Suspense>
      </main>
    </div>
  </div>
}

export default function App() {
  const [session, setSession] = useState<Session | null>(null)
  const [loading, setLoading] = useState(Boolean(supabase))
  const [authError, setAuthError] = useState('')
  const navigate = useNavigate()
  const location = useLocation()

  useEffect(() => {
    if (!supabase) return
    let active = true
    void supabase.auth.getSession().then(({ data, error }) => {
      if (!active) return
      if (error) setAuthError(error.message)
      setSession(data.session)
      setLoading(false)
    }).catch((error: Error) => { if (active) { setAuthError(error.message); setLoading(false) } })
    const { data: { subscription } } = supabase.auth.onAuthStateChange((event, updatedSession) => {
      setSession(updatedSession)
      setAuthError('')
      setLoading(false)
      if (event === 'PASSWORD_RECOVERY') navigate('/reset-password', { replace: true })
    })
    return () => { active = false; subscription.unsubscribe() }
  }, [navigate])

  // With direct access the workspace always runs as its configured account, so there is no
  // sign-in screen: any other or missing session is replaced by that account's session.
  const needsDirectAccess = Boolean(directAccess && !loading && !authError &&
    session?.user.email?.toLowerCase() !== directAccess.email)

  useEffect(() => {
    if (!needsDirectAccess) return
    let active = true
    void openDirectAccess().then((message) => {
      if (active && message) setAuthError(`Direct access could not open the workspace: ${message}`)
    })
    return () => { active = false }
  }, [needsDirectAccess])

  if (configurationError) return <main className="auth-screen"><div className="card auth-card"><Brand /><h1>Configuration required</h1><p className="notice error" role="alert">{configurationError}</p></div></main>
  if (loading) return <main className="auth-screen" role="status">Loading your workspace…</main>
  if (authError) return <main className="auth-screen"><div className="card auth-card"><h1>Session unavailable</h1><p role="alert" className="notice error">{authError}</p><Button onClick={() => window.location.reload()}>Retry</Button></div></main>
  if (needsDirectAccess) return <main className="auth-screen" role="status">Opening the workspace…</main>
  if (supabase && location.pathname === '/reset-password') return <Login key="reset" recovery session={session} />
  if (supabase && !session) return <Login session={session} />
  if (location.pathname === '/login') return <Navigate to="/" replace />
  return <Shell session={session} />
}
