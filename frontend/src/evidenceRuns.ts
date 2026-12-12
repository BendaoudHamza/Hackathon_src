import { z } from 'zod'
import { investigationSchema } from './investigations'
import { store, supabase } from './store'
import type { Claim } from './domain'

const itemSchema = z.object({
  evidence_id: z.string().regex(/^ev-[a-z0-9-]+$/),
  kind: z.enum(['observation', 'finding']),
  field: z.string().min(1),
  value: z.json(),
  source_type: z.enum(['claim', 'document', 'image', 'contract', 'audio', 'check']),
  source_ref: z.string().min(1),
  attachment_id: z.uuid().nullable(),
  location: z.record(z.string(), z.json()),
  original_text: z.string().nullable(),
  summary: z.string().min(1),
  method: z.string().min(1),
  model_version: z.string().nullable(),
  confidence: z.number().min(0).max(1).nullable(),
})
const linkSchema = z.object({
  finding_evidence_id: z.string(),
  supporting_evidence_id: z.string(),
})
const reportSchema = z.object({
  investigation: investigationSchema.optional(),
  fraud: z.json().optional(),
  consistency: z.json().optional(),
  schema_version: z.literal('1.0'),
  run_id: z.uuid(),
  claim_uuid: z.uuid(),
  claim_id: z.string(),
  evidence: z.array(itemSchema),
  evidence_links: z.array(linkSchema),
  issues: z.array(z.object({ code: z.string(), detail: z.string().nullish(), attachment_id: z.uuid().nullish() })),
})

export type EvidenceRun = z.infer<typeof reportSchema>
const routeSchema = z.object({
  attachment_id: z.uuid(), business_category: z.string(),
  mime_type: z.string(), readers: z.array(z.string()), status: z.string(),
  sha256_verified: z.boolean().optional(),
})
const jobSchema = z.object({
  status: z.enum(['queued', 'processing', 'completed', 'failed']),
  run_id: z.uuid(), last_error: z.string().nullable(),
  document_routes: z.array(routeSchema),
})
export type EvidenceJob = z.infer<typeof jobSchema>

export async function loadEvidenceJob(claim: Claim): Promise<EvidenceJob | null> {
  if (!supabase || claim.status !== 'submitted') return null
  const { data, error } = await supabase.from('evidence_jobs')
    .select('status,run_id,last_error,document_routes').eq('claim_id', claim.id).maybeSingle()
  if (error) throw new Error('Document extraction status is unavailable.')
  return data ? jobSchema.parse(data) : null
}

function parseReport(input: unknown, claim: Claim): EvidenceRun {
  const report = reportSchema.parse(input)
  if (report.claim_uuid !== claim.id || report.claim_id !== claim.claimId) {
    throw new Error('This evidence report belongs to another claim.')
  }
  const records = new Map(report.evidence.map((item) => [item.evidence_id, item]))
  const attachments = new Set(claim.attachments.map((file) => file.id))
  if (records.size !== report.evidence.length || report.evidence.some((item) =>
    item.attachment_id && !attachments.has(item.attachment_id))) {
    throw new Error('The evidence report contains an invalid source reference.')
  }
  const pairs = new Set<string>()
  const findings = new Set<string>()
  for (const link of report.evidence_links) {
    const pair = link.finding_evidence_id + '/' + link.supporting_evidence_id
    if (pairs.has(pair) || records.get(link.finding_evidence_id)?.kind !== 'finding' ||
        records.get(link.supporting_evidence_id)?.kind !== 'observation') {
      throw new Error('The evidence report contains an invalid citation.')
    }
    pairs.add(pair)
    findings.add(link.finding_evidence_id)
  }
  if (report.evidence.some((item) => item.kind === 'finding' && !findings.has(item.evidence_id))) {
    throw new Error('A finding has no supporting observations.')
  }
  return report
}

const localKey = (claimId: string) => 'vericlaim.evidence.' + claimId

export async function loadEvidenceRun(claim: Claim, runId?: string): Promise<EvidenceRun | null> {
  if (store.isDemo) {
    const stored = localStorage.getItem(localKey(claim.id))
    return stored ? parseReport(JSON.parse(stored), claim) : null
  }
  if (!supabase) return null
  let query = supabase.from('investigation_runs')
    .select('run_id,issues,evidence(*),evidence_links(*)').eq('claim_id', claim.id)
  if (runId) query = query.eq('run_id', runId)
  const { data, error } = await query
    .order('created_at', { ascending: false }).order('run_id', { ascending: false }).limit(1).maybeSingle()
  if (error) throw new Error('Evidence runs are unavailable.')
  return data ? parseReport({ ...data, schema_version: '1.0', claim_uuid: claim.id, claim_id: claim.claimId }, claim) : null
}

export async function openLocalEvidenceRun(file: File, claim: Claim): Promise<EvidenceRun> {
  if (!store.isDemo || file.size > 2 * 1024 * 1024) throw new Error('Select a local evidence report under 2 MiB.')
  const report = parseReport(JSON.parse(await file.text()), claim)
  localStorage.setItem(localKey(claim.id), JSON.stringify(report))
  return report
}

export function evidenceValue(value: z.infer<ReturnType<typeof z.json>>) {
  if (value === null) return 'Unknown'
  if (typeof value === 'object' && 'amount' in value && typeof value.amount === 'number') {
    const amount = String(value.amount) + (typeof value.currency === 'string' ? ' ' + value.currency : ' (currency unknown)')
    if ('description' in value && typeof value.description === 'string') {
      const tax = value.price_basis === 'before_tax' ? ' before tax' : value.price_basis === 'including_tax' ? ' including tax' : ''
      return value.description + ' · ' + amount + tax
    }
    return amount
  }
  return typeof value === 'object' ? JSON.stringify(value) : String(value)
}

export function evidenceLocation(location: Record<string, z.infer<ReturnType<typeof z.json>>>) {
  return [
    typeof location.json_pointer === 'string' ? location.json_pointer : '',
    typeof location.page === 'number' ? 'Page ' + location.page : '',
    typeof location.line === 'number'
      ? typeof location.line_end === 'number' && location.line_end !== location.line
        ? 'Lines ' + location.line + '–' + location.line_end
        : 'Line ' + location.line
      : '',
    Array.isArray(location.ocr_lines) && location.ocr_lines.every((line) => typeof line === 'number')
      ? 'OCR regions ' + location.ocr_lines.join(', ')
      : typeof location.ocr_line === 'number' ? 'OCR line ' + location.ocr_line : '',
    Array.isArray(location.bbox) && location.bbox.every((value) => typeof value === 'number')
      ? 'Image region (x, y, width, height) ' + location.bbox.map((value) => Math.round(Number(value) * 100) + '%').join(', ')
      : '',
  ].filter(Boolean).join(' · ')
}

export function evidenceJson(report: EvidenceRun, claim: Claim) {
  const sources = { claim: 'form', document: 'pdf', image: 'image', contract: 'contract', audio: 'audio', check: 'form' }
  const directMethods = new Set(['parsed_claim', 'parsed_document_json', 'direct_pdf_text', 'direct_text',
    'catalog_lookup', 'catalog_contract_text'])
  return {
    claim_id: report.claim_id, domain: 'auto',
    evidences: report.evidence.map((record) => {
      const direct = directMethods.has(record.method)
      const confidenceBasis = record.confidence != null ? 'model' : direct ? 'direct_source' : 'unavailable'
      const { evidence_id, source_type, source_ref, summary, confidence, ...provenance } = record
      return {
        evidence_id, source_type: sources[source_type], source_ref, claim: summary,
        confidence: confidence ?? (direct ? 1 : 0),
        attributes: {
          ...provenance, source_type, confidence_available: confidenceBasis !== 'unavailable',
          confidence_basis: confidenceBasis,
          business_category: claim.attachments.find((file) => file.id === record.attachment_id)?.category ?? null,
          supporting_ids: report.evidence_links.filter((link) => link.finding_evidence_id === evidence_id)
            .map((link) => link.supporting_evidence_id),
        },
      }
    }),
    fraud: report.fraud ?? { status: 'pending' },
    consistency: report.consistency ?? { status: 'pending' },
  }
}
