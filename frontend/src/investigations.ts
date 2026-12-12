import { z } from 'zod'
import expectedResults from './fixtures/expected-results.json'
import { supabase } from './store'
import type { Claim } from './domain'

export const stages = [
  ['received', 'Claim received'], ['validation', 'Input validation'], ['storage', 'Supporting files stored'],
  ['documents', 'Document extraction'], ['vision', 'Vehicle damage analysis'], ['evidence', 'EvidenceStore generation'],
  ['policy', 'Policy retrieval'], ['consistency', 'Consistency analysis'], ['fraud', 'Fraud risk assessment'],
  ['coverage', 'Coverage evaluation'], ['recommendation', 'Recommendation generation'], ['citations', 'Citation verification'],
  ['report', 'Report generation'],
] as const

const stepSchema = z.object({ id: z.string(), status: z.enum(['pending', 'queued', 'processing', 'completed', 'failed', 'skipped', 'requires_review']), started_at: z.string().optional(), completed_at: z.string().optional(), duration_ms: z.number().nonnegative().optional(), message: z.string().optional(), output_reference: z.string().optional() })
const evidenceSchema = z.object({ evidence_id: z.string(), source_type: z.string(), claim: z.string(), source_ref: z.string().optional(), attachment_id: z.string().optional(), location: z.string().optional(), confidence: z.number().min(0).max(1).optional(), method: z.string().optional(), validation_status: z.string().optional(), related_ids: z.array(z.string()).optional() })
const resultSchema = z.object({
  coverage_decision: z.enum(['covered', 'not_covered', 'undetermined']),
  route: z.enum(['automatic', 'human_review', 'fraud_review']),
  fraud_risk: z.enum(['low', 'medium', 'high', 'unknown']),
  fraud_score: z.number().min(0).max(1).nullable().optional(),
  explanations: z.array(z.string()).optional(),
  citations: z.array(z.string()).default([]),
  evidence_store: z.object({ evidences: z.array(evidenceSchema), consistency: z.object({ issues: z.array(z.string()).optional() }).optional() }).optional(),
  eligible_amount_eur: z.number().nonnegative().optional(), deductible_eur: z.number().nonnegative().optional(),
  processing_ms: z.number().nonnegative().optional(),
  fraud_signals: z.array(z.object({ label: z.string(), evidence_ids: z.array(z.string()).default([]) })).optional(),
  comparisons: z.array(z.object({ label: z.string(), declaration: z.string(), finding: z.string(), status: z.string(), evidence_ids: z.array(z.string()).default([]) })).optional(),
  clauses: z.array(z.object({ id: z.string(), excerpt: z.string().optional(), evidence_id: z.string().optional() })).optional(),
  documents: z.array(z.object({ attachment_id: z.string(), text: z.string().optional(), fields: z.record(z.string(), z.union([z.string(), z.number(), z.boolean(), z.null()])).optional(), confidence: z.number().min(0).max(1).optional() })).optional(),
  damage: z.array(z.object({ attachment_id: z.string(), label: z.string(), part: z.string().optional(), box: z.tuple([z.number().min(0).max(1), z.number().min(0).max(1), z.number().min(0).max(1), z.number().min(0).max(1)]).optional(), confidence: z.number().min(0).max(1).optional(), model: z.string().optional(), version: z.string().optional() })).optional(),
  report_text: z.string().optional(), decision_letter: z.string().optional(), recommended_actions: z.array(z.string()).optional(),
})

export const investigationSchema = z.object({
  claim_id: z.string(), status: z.enum(['queued', 'processing', 'completed', 'failed', 'requires_review']),
  steps: z.array(stepSchema), result: resultSchema.nullable(), updated_at: z.string(),
})

export type Investigation = z.infer<typeof investigationSchema> & { fixture?: boolean }
export type InvestigationResult = z.infer<typeof resultSchema>

const fixtureExplanations: Record<string, string> = {
  'CLM-SYN-001': 'The declared collision and supporting estimate match the supplied example. The contract applies a €300 deductible to the €1,850 estimate.',
  'CLM-SYN-002': 'The supporting repair estimate is missing. The supplied example routes the case to an investigator.',
  'CLM-SYN-003': 'The supplied estimate totals €1,850 and predates the declared incident. The form reports €9,800, so the example calls for fraud review.',
  'CLM-SYN-004': 'The declared loss is an engine failure without a collision. The synthetic contract excludes that loss.',
}

const fixtureClauses: Record<string, string> = {
  'C-01': 'Collision coverage depends on the policy dates and evidence consistent with the incident.',
  'C-02': 'Mechanical failure without an insured collision is excluded from collision damage coverage.',
  'C-03': 'A claim with missing evidence requires human review.',
  'C-04': 'Material contradictions in the claim evidence require fraud review.',
  'C-05': 'The policy deductible is subtracted from the eligible repair amount.',
}

export function fixtureInvestigation(claim: Claim): Investigation | null {
  if (!claim.fixture) return null
  const fixture = expectedResults.find((item) => item.claim_id === claim.claimId)
  if (!fixture) return null
  const estimate = claim.attachments.find((attachment) => attachment.filename === 'repair-estimate.txt')
  const evidence = [{
    evidence_id: 'ev-form-incident', source_type: 'form', claim: claim.incidentDescription,
    source_ref: 'claims.json', location: `${claim.claimId}.incident`, method: 'Sample fixture',
  }, {
    evidence_id: 'ev-form-amount', source_type: 'form', claim: `Claimed amount ${claim.estimatedAmount} EUR`,
    source_ref: 'claims.json', location: `${claim.claimId}.estimated_amount_eur`, method: 'Sample fixture',
  }]
  const estimateEvidence = estimate ? [{
    evidence_id: 'ev-estimate-amount', source_type: 'document', claim: 'Repair estimate totals 1850 EUR',
    source_ref: estimate.filename, location: 'Lines 5–6', attachment_id: estimate.id, method: 'Sample fixture',
  }] : []
  const clauses = fixture.required_citations.map((id) => ({ id, excerpt: fixtureClauses[id], evidence_id: `ev-contract-${id.toLowerCase()}` }))
  const contractEvidence = clauses.map((clause) => ({
    evidence_id: clause.evidence_id, source_type: 'contract', claim: clause.excerpt,
    source_ref: 'auto-policy-synthetic.md', location: clause.id, method: 'Sample fixture',
  }))
  const showsEstimateInDecision = claim.claimId === 'CLM-SYN-001' || claim.claimId === 'CLM-SYN-003'
  const result = resultSchema.parse({
    ...fixture, citations: [...clauses.map((clause) => clause.evidence_id), ...(showsEstimateInDecision ? estimateEvidence.map((item) => item.evidence_id) : [])], clauses,
    evidence_store: { evidences: [...evidence, ...estimateEvidence, ...contractEvidence] },
    explanations: [fixtureExplanations[claim.claimId]],
    ...(estimate ? { documents: [{ attachment_id: estimate.id, fields: { total_eur: 1850, estimated_on: '2026-11-18', reference: 'DEV-001' } }] } : {}),
    ...(claim.claimId === 'CLM-SYN-003' ? { fraud_signals: [{ label: 'Claimed amount and repair estimate differ', evidence_ids: ['ev-form-amount', 'ev-estimate-amount'] }] } : {}),
    ...(claim.claimId === 'CLM-SYN-001' ? { eligible_amount_eur: 1550, deductible_eur: 300 } : {}),
  })
  return { claim_id: claim.id, status: 'completed', steps: [], result, updated_at: claim.updatedAt, fixture: true }
}

async function localInvestigation(claim: Claim): Promise<Investigation | null> {
  if (claim.fixture) return fixtureInvestigation(claim)

  try {
    const { loadEvidenceRun } = await import('./evidenceRuns')
    const report = await loadEvidenceRun(claim)
    const investigation = report?.investigation

    if (investigation?.claim_id === claim.id) {
      return investigation
    }
  } catch (error) {
    console.warn('Invalid local investigation report', claim.id, error)
  }

  return null
}

export async function listInvestigations(claims: Claim[]): Promise<Record<string, Investigation>> {
  if (!supabase) {
    const outcomes: Record<string, Investigation> = {}

    await Promise.all(claims.map(async (claim) => {
      const investigation = await localInvestigation(claim)
      if (investigation) outcomes[claim.id] = investigation
    }))

    return outcomes
  }
  if (claims.length === 0) return {}
  const { data, error } = await supabase.from('investigations').select('*')
  if (error) throw new Error(error.message)
  return Object.fromEntries(data.map((row) => { const item = investigationSchema.parse(row); return [item.claim_id, item] }))
}

export async function getInvestigation(claim: Claim): Promise<Investigation | null> {
  if (!supabase) return localInvestigation(claim)
  const { data, error } = await supabase.from('investigations').select('*').eq('claim_id', claim.id).maybeSingle()
  if (error) throw new Error(error.message)
  return data ? investigationSchema.parse(data) : null
}

export function subscribeToInvestigation(id: string, onChange: () => void): () => void {
  if (!supabase) return () => {}
  const db = supabase
  const channel = db.channel(`claim-investigation-${id}-${crypto.randomUUID()}`).on('postgres_changes', {
    event: '*', schema: 'public', table: 'investigations', filter: `claim_id=eq.${id}`,
  }, onChange).subscribe()
  return () => { void db.removeChannel(channel) }
}
