import { useEffect, useMemo, useState, type ReactNode } from 'react'
import { ArrowDownWideNarrow, ArrowLeft, ArrowRight, CalendarDays, ChevronRight, ClipboardCheck, FileCheck2, FilePlus2, Files, FolderClock, Paperclip, Search, ShieldAlert } from 'lucide-react'
import { Link, useSearchParams } from 'react-router-dom'
import type { Claim } from './domain'
import { listInvestigations, type Investigation } from './investigations'
import { store } from './store'
import { Button } from './components/ui/button'

type View = 'dashboard' | 'all' | 'drafts' | 'investigations' | 'review'

const copy = {
  dashboard: { heading: 'Claims overview', detail: 'Manage submissions and review investigation activity.' },
  all: { heading: 'All claims', detail: 'Find a submitted claim or pick up an existing draft.' },
  drafts: { heading: 'Drafts', detail: 'Resume incomplete claims and prepare them for submission.' },
  investigations: { heading: 'Investigations', detail: 'Track submitted claims as evidence and findings become available.' },
  review: { heading: 'Human review', detail: 'Open claims referred for manual or fraud review.' },
}

export function money(raw: string | number | null | undefined, currency = 'EUR') {
  if (raw == null || raw === '' || !Number.isFinite(Number(raw))) return '—'
  return new Intl.NumberFormat('en-IE', { style: 'currency', currency: /^[A-Z]{3}$/.test(currency) ? currency : 'EUR', maximumFractionDigits: 2, minimumFractionDigits: 0 }).format(Number(raw))
}

export function shortDate(value?: string | null, withYear = true) {
  if (!value) return '—'
  const date = new Date(value.length === 10 ? `${value}T00:00:00Z` : value)
  return Number.isNaN(date.valueOf()) ? '—' : new Intl.DateTimeFormat('en-GB', { month: 'short', day: 'numeric', year: withYear ? 'numeric' : undefined, timeZone: 'UTC' }).format(date)
}

export function titleCase(value: string | undefined | null) {
  if (!value) return '—'
  const words = value.replace(/[_-]/g, ' ')
  return words.charAt(0).toUpperCase() + words.slice(1)
}

export function Badge({ tone = 'neutral', children }: { tone?: string; children: ReactNode }) {
  return <span className={`badge badge-${tone}`}><span className="badge-dot" />{children}</span>
}

function investigationStatus(claim: Claim, investigation?: Investigation) {
  if (claim.status === 'draft') return { label: 'Draft', tone: 'neutral' }
  if (investigation?.result?.route === 'fraud_review') return { label: 'Fraud review', tone: 'red' }
  if (investigation?.result?.route === 'human_review' || investigation?.status === 'requires_review') return { label: 'Human review', tone: 'amber' }
  if (investigation?.status === 'completed') return { label: 'Completed', tone: 'green' }
  if (investigation?.status === 'failed') return { label: 'Failed', tone: 'red' }
  if (investigation?.status === 'processing') return { label: 'Processing', tone: 'blue' }
  return { label: 'Awaiting investigation', tone: 'blue' }
}

export function ClaimsPage({ view }: { view: View }) {
  const [params, setParams] = useSearchParams()
  const [claims, setClaims] = useState<Claim[]>([])
  const [investigations, setInvestigations] = useState<Record<string, Investigation>>({})
  const [error, setError] = useState('')
  const [statusError, setStatusError] = useState('')
  const [loading, setLoading] = useState(true)
  const [retry, setRetry] = useState(0)
  const [status, setStatus] = useState('all')
  const [since, setSince] = useState('')
  const [until, setUntil] = useState('')
  const [sort, setSort] = useState('updated')
  const [ascending, setAscending] = useState(false)
  const [page, setPage] = useState(0)
  const query = params.get('q') ?? ''
  const isDashboard = view === 'dashboard'

  useEffect(() => {
    let active = true
    setError('')
    setStatusError('')
    setLoading(true)
    void store.listClaims().then(async (items) => {
      if (!active) return
      setClaims(items)
      try {
        const outcomes = await listInvestigations(items)
        if (active) setInvestigations(outcomes)
      } catch {
        if (active) setStatusError('Investigation status is temporarily unavailable. Claim records are still accessible.')
      }
    }).catch((cause: Error) => { if (active) setError(cause.message) }).finally(() => { if (active) setLoading(false) })
    return () => { active = false }
  }, [view, retry])

  const summary = useMemo(() => {
    const all = Object.values(investigations)
    return {
      drafts: claims.filter((claim) => claim.status === 'draft').length,
      submitted: claims.filter((claim) => claim.status === 'submitted').length,
      completed: all.filter((item) => item.status === 'completed').length,
      processing: all.filter((item) => item.status === 'processing' || item.status === 'queued').length,
      human: all.filter((item) => item.result?.route === 'human_review' || (!item.result && item.status === 'requires_review')).length,
      fraud: all.filter((item) => item.result?.route === 'fraud_review').length,
    }
  }, [claims, investigations])

  const filtered = useMemo(() => {
    const search = query.trim().toLowerCase()
    return claims.filter((claim) => {
      const investigation = investigations[claim.id]
      const route = investigation?.result?.route
      if (view === 'drafts' && claim.status !== 'draft') return false
      if (view === 'investigations' && claim.status !== 'submitted') return false
      if (view === 'review' && route !== 'human_review' && route !== 'fraud_review' && investigation?.status !== 'requires_review') return false
      if (status !== 'all' && claim.status !== status && investigation?.status !== status && route !== status) return false
      if (search && ![claim.claimId, claim.policyId].some((value) => value.toLowerCase().includes(search))) return false
      return (!since || claim.incidentDate >= since) && (!until || claim.incidentDate <= until)
    }).sort((left, right) => {
      let comparison: number
      if (sort === 'amount') comparison = Number(left.estimatedAmount || 0) - Number(right.estimatedAmount || 0)
      else if (sort === 'incident') comparison = left.incidentDate.localeCompare(right.incidentDate)
      else if (sort === 'claim') comparison = left.claimId.localeCompare(right.claimId)
      else comparison = left.updatedAt.localeCompare(right.updatedAt)
      return ascending ? comparison : -comparison
    })
  }, [claims, investigations, view, status, query, since, until, sort, ascending])

  const perPage = isDashboard ? 5 : 9
  const lastPage = Math.max(0, Math.ceil(filtered.length / perPage) - 1)
  const currentPage = Math.min(page, lastPage)
  const shown = isDashboard ? filtered.slice(0, perPage) : filtered.slice(currentPage * perPage, (currentPage + 1) * perPage)
  const cards = [
    { label: 'Total claims', value: claims.length, icon: Files, tone: 'blue', detail: 'Across this workspace', to: '/claims' },
    { label: 'Draft claims', value: summary.drafts, icon: FolderClock, tone: 'slate', detail: 'Ready to resume', to: '/drafts' },
    { label: 'Submitted', value: summary.submitted, icon: ClipboardCheck, tone: 'green', detail: `${summary.processing} in progress · ${summary.completed} completed`, to: '/investigations' },
    { label: 'Requires review', value: summary.human + summary.fraud, icon: ShieldAlert, tone: 'amber', detail: `${summary.human} human review · ${summary.fraud} fraud review`, to: '/review' },
  ]

  return <>
    <div className="page-heading"><div><h1>{copy[view].heading}</h1><p>{copy[view].detail}</p></div><Button asChild><Link to="/new"><FilePlus2 size={17} />New claim</Link></Button></div>
    {error && <div className="notice error error-actions" role="alert"><span>{error}</span><Button variant="secondary" onClick={() => setRetry(retry + 1)}>Retry</Button></div>}
    {statusError && <div className="notice warning" role="alert">{statusError}</div>}
    {isDashboard && <section className="overview-grid" aria-label="Claim activity">{cards.map(({ icon: Icon, ...card }) => <Link className="card overview-card" key={card.label} to={card.to}>
      <div className="overview-top"><span className={`metric-icon ${card.tone}`}><Icon size={19} strokeWidth={1.9} /></span><ChevronRight className="metric-arrow" size={16} /></div><p>{card.label}</p><strong>{loading || error ? '—' : card.value}</strong><small>{card.detail}</small>
    </Link>)}</section>}
    <section className="card records" aria-label={isDashboard ? 'Recent claims' : 'Claim records'}>
      <div className="records-header"><div><h2>{isDashboard ? 'Recent claims' : 'Claim records'}</h2><p>{isDashboard ? 'Open a claim to see its policy, documents, and status.' : `${filtered.length} ${filtered.length === 1 ? 'claim' : 'claims'}`}</p></div>{isDashboard && <Button variant="secondary" asChild><Link to="/claims">View all claims <ArrowRight size={15} /></Link></Button>}</div>
      {!isDashboard && <div className="list-toolbar">
        <label className="filter-search"><Search size={16} /><input aria-label="Filter claims" placeholder="Claim or policy ID" value={query} onChange={(event) => { setParams(event.target.value ? { q: event.target.value } : {}, { replace: true }); setPage(0) }} /></label>
        <select aria-label="Filter by status" value={status} onChange={(event) => { setStatus(event.target.value); setPage(0) }}><option value="all">All statuses</option><option value="draft">Draft</option><option value="submitted">Submitted</option><option value="processing">Processing</option><option value="completed">Completed</option><option value="human_review">Human review</option><option value="fraud_review">Fraud review</option></select>
        <label className="date-filter"><CalendarDays size={15} />From<input type="date" aria-label="Incident date from" value={since} onChange={(event) => { setSince(event.target.value); setPage(0) }} /></label>
        <label className="date-filter">To<input type="date" aria-label="Incident date to" value={until} onChange={(event) => { setUntil(event.target.value); setPage(0) }} /></label>
        <select aria-label="Sort claims" value={sort} onChange={(event) => { setSort(event.target.value); setPage(0) }}><option value="updated">Last updated</option><option value="incident">Incident date</option><option value="amount">Estimated amount</option><option value="claim">Claim ID</option></select>
        <button type="button" className="icon-button control-button" title="Reverse sort order" aria-label={ascending ? 'Sort descending' : 'Sort ascending'} onClick={() => { setAscending(!ascending); setPage(0) }}><ArrowDownWideNarrow size={17} style={{ transform: ascending ? 'scaleY(-1)' : undefined }} /></button>
      </div>}
      {loading ? <div className="empty-state" role="status">Loading claims…</div> : error ? <div className="empty-state">Claim records are unavailable.</div> : shown.length === 0 ? <div className="empty-state"><span className="empty-icon"><Files size={24} /></span><h3>{claims.length ? 'No matching claims' : 'No claims yet'}</h3><p>{claims.length ? 'Try a different filter or change the search.' : 'Create a claim to collect incident details and supporting evidence.'}</p>{!claims.length && <Button asChild><Link to="/new"><FilePlus2 size={16} />Create a claim</Link></Button>}</div> : <div className="table-scroll"><table className="claims-table"><thead><tr><th>Claim ID</th><th>Incident</th><th>Estimate</th><th>Files</th><th>Submitted</th><th>Investigation</th><th>Risk</th><th><span className="sr-only">Actions</span></th></tr></thead><tbody>
        {shown.map((claim) => {
          const investigation = investigations[claim.id]
          const badge = investigationStatus(claim, investigation)
          const link = `/claims/${claim.id}${claim.status === 'draft' ? '/edit' : ''}`
          const risk = investigation?.result?.fraud_risk
          return <tr key={claim.id}><td><Link className="claim-link" to={link}>{claim.claimId || 'Untitled draft'}</Link><span className="table-secondary">{claim.policyId || 'Policy pending'}</span></td><td><span className="table-main">{titleCase(claim.incidentType)}</span><span className="table-secondary">{shortDate(claim.incidentDate)}</span></td><td className="tabular">{money(claim.estimatedAmount, claim.currency)}</td><td><span className="table-inline"><Paperclip size={14} />{claim.attachments.length}</span></td><td>{claim.status === 'submitted' ? shortDate(claim.declaredAt) : '—'}</td><td><Badge tone={badge.tone}>{badge.label}</Badge></td><td>{risk ? <span className={`risk-label risk-${risk}`}>{titleCase(risk)}</span> : '—'}</td><td><Link to={link} className="table-open" aria-label={`${claim.status === 'draft' ? 'Resume' : 'Open'} ${claim.claimId || 'draft'}`} title={claim.status === 'draft' ? 'Resume draft' : 'Open claim'}><ChevronRight size={18} /></Link></td></tr>
        })}
      </tbody></table></div>}
      {!loading && !error && filtered.length > 0 && <div className="records-footer"><span>{isDashboard ? `${shown.length} of ${filtered.length} claims` : `Showing ${currentPage * perPage + 1}–${currentPage * perPage + shown.length} of ${filtered.length}`}</span>{isDashboard ? <span className="table-inline"><FileCheck2 size={14} /> Submission history</span> : <div className="pagination"><Button variant="secondary" aria-label="Previous page" disabled={currentPage === 0} onClick={() => setPage(currentPage - 1)}><ArrowLeft size={15} /></Button><span>{currentPage + 1} / {lastPage + 1}</span><Button variant="secondary" aria-label="Next page" disabled={currentPage >= lastPage} onClick={() => setPage(currentPage + 1)}><ArrowRight size={15} /></Button></div>}</div>}
    </section>
  </>
}
