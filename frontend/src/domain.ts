import { z } from 'zod'

export const MAX_ATTACHMENTS = 20
export const MAX_ATTACHMENT_BYTES = 20 * 1024 * 1024
export const ACCEPTED_ATTACHMENTS = '.pdf,.txt,.json,.jpg,.jpeg,.png,.webp,.svg'
export const ATTACHMENT_BUCKET = 'claim-attachments'

export const attachmentCategories = {
  vehicle_photo: 'Vehicle photo',
  repair_estimate: 'Repair estimate',
  accident_declaration: 'Accident declaration',
  policy_document: 'Policy document',
  supporting_document: 'Supporting document',
} as const

export type AttachmentCategory = keyof typeof attachmentCategories
export type AttachmentStatus = 'pending' | 'uploaded' | 'failed' | 'deleting'

export interface ClaimFields {
  claimId: string
  policyId: string
  incidentDate: string
  incidentLocation: string
  incidentType: string
  incidentDescription: string
  estimatedAmount: string
  currency: string
  reportedBy: string
  declaredAt: string
}

export interface Attachment {
  id: string
  claimId: string
  filename: string
  bucket: string
  storagePath: string
  extension: string
  declaredMime: string
  mime: string
  category: AttachmentCategory
  size: number
  sha256: string
  createdAt: string
  uploadedAt?: string
  status: AttachmentStatus
  originalReference: string | null
}

export interface Policy {
  policyId: string
  product: string
  effectiveFrom: string | null
  effectiveTo: string | null
  coverage: string[]
  deductibleEur: number
  contractRef: string | null
}

export interface Claim extends ClaimFields {
  id: string
  status: 'draft' | 'submitted'
  attachments: Attachment[]
  createdAt: string
  updatedAt: string
  warnings: string[]
  originalPayload: unknown
  fixture?: boolean
}

export interface AttachmentReference {
  path: string
  filename: string
  declaredType: string | null
  category: AttachmentCategory
}

export interface ImportedClaim {
  fields: ClaimFields
  references: AttachmentReference[]
  originalPayload: unknown
}

export const incidentTypes = ['collision', 'mechanical_failure', 'theft', 'glass_damage', 'other'] as const

function today() {
  const date = new Date()
  const offset = date.getTimezoneOffset()
  return new Date(date.getTime() - offset * 60_000).toISOString().slice(0, 10)
}

const calendarDate = z.string().regex(/^\d{4}-\d{2}-\d{2}$/, 'Enter a valid incident date.').refine(
  (value) => {
    const timestamp = Date.parse(value)
    return Number.isFinite(timestamp) && new Date(timestamp).toISOString().slice(0, 10) === value
  },
  'Enter a valid incident date.',
)
const identifier = /^[a-z\d][a-z\d._-]{0,79}$/i
const validAmount = /^\d{1,10}(?:\.\d{1,2})?$/

const claimFieldsSchema = z.object({
  claimId: z.string().trim().regex(identifier, 'Enter a claim ID using letters, numbers, dots, underscores, or hyphens.'),
  policyId: z.string().trim().regex(identifier, 'Enter a valid policy ID.'),
  incidentDate: calendarDate.refine((value) => value <= today(), 'The incident date cannot be in the future.'),
  incidentLocation: z.string().trim().max(240, 'Use at most 240 characters.'),
  incidentType: z.string().refine(
    (value) => incidentTypes.some((type) => type === value),
    'Select an incident type.',
  ),
  incidentDescription: z.string().trim().min(1, 'Describe what happened.').max(4000, 'Use at most 4,000 characters.'),
  estimatedAmount: z.string().trim().regex(validAmount, 'Enter an amount with up to two decimal places.'),
  currency: z.literal('EUR'),
  reportedBy: z.string().trim().min(1, 'Choose who reported the claim.').max(80, 'Use at most 80 characters.'),
  declaredAt: z.string().refine(
    (value) => value === '' || Number.isFinite(Date.parse(value)),
    'Enter a valid declaration timestamp.',
  ),
}).refine(
  (value) => !value.declaredAt || !Number.isFinite(Date.parse(value.declaredAt)) ||
    value.incidentDate <= new Date(value.declaredAt).toISOString().slice(0, 10),
  { path: ['incidentDate'], message: 'The incident cannot occur after the declaration.' },
)

export function blankClaimFields(): ClaimFields {
  const id = crypto.randomUUID().slice(0, 8).toUpperCase()
  return {
    claimId: 'CLM-' + today().replaceAll('-', '') + '-' + id,
    policyId: '',
    incidentDate: '',
    incidentLocation: '',
    incidentType: '',
    incidentDescription: '',
    estimatedAmount: '',
    currency: 'EUR',
    reportedBy: 'policyholder',
    declaredAt: '',
  }
}

export function validateClaimFields(fields: ClaimFields) {
  const result = claimFieldsSchema.safeParse(fields)
  const errors: Partial<Record<keyof ClaimFields, string>> = {}
  if (!result.success) {
    for (const issue of result.error.issues) {
      const key = issue.path[0] as keyof ClaimFields
      errors[key] ??= issue.message
    }
  }
  return errors
}

const attachmentRefSchema = z.union([
  z.string().trim().min(1).max(1000),
  z.object({ path: z.string().trim().min(1).max(1000), type: z.string().max(100).optional() }),
])
const importSchema = z.object({
  claim_id: z.string().trim().min(1).max(80),
  domain: z.literal('auto').optional(),
  declared_at: z.string().max(80).optional(),
  policy_id: z.string().trim().max(80).optional(),
  policy: z.object({ policy_id: z.string().trim().max(80).optional() }).optional(),
  incident: z.object({
    date: z.string().max(30).optional(),
    location: z.string().max(240).optional(),
    type: z.string().max(80).optional(),
    description: z.string().max(4000).optional(),
    estimated_amount_eur: z.number().finite().optional(),
  }),
  estimated_amount_eur: z.number().finite().optional(),
  currency: z.string().max(8).optional(),
  reported_by: z.string().max(80).optional(),
  attachments: z.array(attachmentRefSchema).max(100).default([]),
})

export function referenceBasename(path: string) {
  return path.split(/[\\/]/).at(-1) || path
}

function categoryFor(name: string, mime: string): AttachmentCategory {
  const value = name.toLowerCase()
  if (/estimate|devis|quote|invoice|facture/.test(value)) return 'repair_estimate'
  if (/declaration|constat|accident[-_ ]report|^claim\.json$/.test(value)) return 'accident_declaration'
  if (/(?:^|[^a-z])(?:policy|police|contracts?|contrats?|assurance|attestation)(?:[^a-z]|$)/.test(value)) return 'policy_document'
  if (mime.startsWith('image/') || /\.(png|jpe?g|webp|svg)$/.test(value)) return 'vehicle_photo'
  return 'supporting_document'
}

export function suggestCategory(file: File): AttachmentCategory {
  return categoryFor(file.name, file.type)
}

export function getImportReferences(payload: unknown): AttachmentReference[] {
  const result = importSchema.safeParse(payload)
  if (!result.success) return []
  return result.data.attachments.map((entry) => {
    const path = typeof entry === 'string' ? entry : entry.path
    const declaredType = typeof entry === 'string' ? null : entry.type ?? null
    const filename = referenceBasename(path)
    const category = categoryFor(filename, declaredType === 'image' ? 'image/' : '')
    return { path, filename, declaredType, category }
  })
}

export function parseClaimImport(input: unknown): ImportedClaim[] {
  let value: unknown = input
  if (typeof input === 'string') {
    try {
      value = JSON.parse(input.replace(/^\uFEFF/, ''))
    } catch {
      throw new Error('The file is not valid JSON.')
    }
  }
  const rawClaims = Array.isArray(value) ? value : [value]
  if (rawClaims.length === 0 || rawClaims.length > 100) throw new Error('Import between 1 and 100 claim objects.')
  return rawClaims.map((originalPayload, index) => {
    const parsed = importSchema.safeParse(originalPayload)
    if (!parsed.success) {
      const first = parsed.error.issues[0]
      const field = first?.path.join('.') || 'claim object'
      throw new Error('Claim ' + (index + 1) + ', ' + field + ': ' + (first?.message || 'invalid format'))
    }
    const data = parsed.data
    const amount = data.estimated_amount_eur ?? data.incident.estimated_amount_eur
    const fields: ClaimFields = {
      claimId: data.claim_id,
      policyId: data.policy_id ?? data.policy?.policy_id ?? '',
      incidentDate: data.incident.date ?? '',
      incidentLocation: data.incident.location ?? '',
      incidentType: data.incident.type ?? '',
      incidentDescription: data.incident.description ?? '',
      estimatedAmount: amount === undefined ? '' : String(amount),
      currency: data.currency ?? 'EUR',
      reportedBy: data.reported_by ?? '',
      declaredAt: data.declared_at ?? '',
    }
    return { fields, references: getImportReferences(originalPayload), originalPayload }
  })
}

export function getWarnings(
  fields: ClaimFields,
  policy: Policy | null,
  attachments: Attachment[],
  originalPayload?: unknown,
): string[] {
  const uploaded = attachments.filter((item) => item.status === 'uploaded')
  const warnings: string[] = []
  if (!uploaded.some((item) => item.category === 'repair_estimate')) {
    warnings.push('Repair estimate missing. This claim may require additional review.')
  }
  if (fields.policyId && !policy) warnings.push('Policy could not be verified in the policy catalog.')
  if (policy && (!policy.effectiveFrom || !policy.effectiveTo)) {
    warnings.push('Policy dates are incomplete in the policy catalog.')
  }
  if (policy?.effectiveFrom && policy.effectiveTo && fields.incidentDate &&
      (fields.incidentDate < policy.effectiveFrom || fields.incidentDate > policy.effectiveTo)) {
    warnings.push('The incident date falls outside the recorded policy period.')
  }
  for (const reference of getImportReferences(originalPayload)) {
    if (!uploaded.some((item) => item.originalReference === reference.path)) {
      warnings.push('Imported attachment not linked: ' + reference.path)
    }
  }
  return [...new Set(warnings)]
}

const mimeByExtension: Record<string, string> = {
  jpg: 'image/jpeg',
  jpeg: 'image/jpeg',
  png: 'image/png',
  webp: 'image/webp',
  svg: 'image/svg+xml',
  pdf: 'application/pdf',
  txt: 'text/plain',
  json: 'application/json',
}

function identifyBinary(bytes: Uint8Array) {
  const starts = (...signature: number[]) => signature.every((byte, position) => bytes[position] === byte)
  if (starts(0xff, 0xd8, 0xff)) return 'image/jpeg'
  if (starts(0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a)) return 'image/png'
  if (starts(0x25, 0x50, 0x44, 0x46, 0x2d)) return 'application/pdf'
  if (starts(0x52, 0x49, 0x46, 0x46) && [0x57, 0x45, 0x42, 0x50].every((byte, i) => bytes[i + 8] === byte)) {
    return 'image/webp'
  }
  return null
}

export async function sha256Bytes(data: ArrayBuffer) {
  const digest = new Uint8Array(await crypto.subtle.digest('SHA-256', data))
  return Array.from(digest, (byte) => byte.toString(16).padStart(2, '0')).join('')
}

export async function inspectAttachment(file: File) {
  if (!file.size) throw new Error('The selected file is empty.')
  if (file.size > MAX_ATTACHMENT_BYTES) throw new Error('Attachments may be up to 20 MiB each.')
  const extension = file.name.toLowerCase().split('.').at(-1) ?? ''
  const expected = mimeByExtension[extension]
  if (!expected) throw new Error('Choose a PDF, TXT, JSON, SVG, JPG, PNG, or WebP file.')
  const data = await file.arrayBuffer()
  let detected = identifyBinary(new Uint8Array(data))
  if (!detected && ['txt', 'json', 'svg'].includes(extension)) {
    let text: string
    try {
      text = new TextDecoder('utf-8', { fatal: true }).decode(data)
    } catch {
      throw new Error('The document must contain valid UTF-8 text.')
    }
    if (text.includes('\u0000')) throw new Error('The selected document contains binary data.')
    if (extension === 'svg') {
      const root = new DOMParser().parseFromString(text, 'image/svg+xml').documentElement
      if (root.localName === 'svg' && root.namespaceURI === 'http://www.w3.org/2000/svg') detected = 'image/svg+xml'
    } else if (extension === 'json') {
      try {
        JSON.parse(text)
        detected = 'application/json'
      } catch {
        throw new Error('The attachment contains invalid JSON.')
      }
    } else if (!/^\s*(?:<!doctype\s+html|<html\b|<svg\b|<script\b)/i.test(text)) {
      detected = 'text/plain'
    }
  }
  if (expected !== detected) throw new Error('The file contents do not match the filename extension.')
  const sha256 = await sha256Bytes(data)
  return { extension, mime: expected, sha256, body: new Blob([data], { type: expected }) }
}

export function formatAmount(amount: string | number | null | undefined, currency = 'EUR') {
  if (amount == null || amount === '' || !Number.isFinite(Number(amount))) return '—'
  return new Intl.NumberFormat('en-IE', { style: 'currency', currency: currency === 'EUR' ? currency : 'EUR' }).format(Number(amount))
}

const exportedAttachment = z.object({
  attachment_id: z.uuid(),
  type: z.string(),
  path: z.string().min(1),
  storage_provider: z.enum(['supabase', 'sample', 'indexeddb']),
  storage_bucket: z.string().min(1),
  storage_path: z.string().min(1),
  filename: z.string().min(1),
  category: z.enum(Object.keys(attachmentCategories) as AttachmentCategory[]),
  mime_type: z.string().min(1),
  declared_mime_type: z.string().nullable(),
  file_extension: z.string().min(1),
  file_size: z.number().int().min(1).max(MAX_ATTACHMENT_BYTES),
  sha256: z.string().regex(/^[a-f\d]{64}$/).nullable(),
  uploaded_at: z.iso.datetime({ offset: true }),
  original_reference: z.string().nullable(),
})

const exportedPolicyContract = z.object({
  contract_ref: z.string().min(1),
  filename: z.string().min(1),
  mime_type: z.string().min(1),
  file_size: z.number().int().min(1).max(MAX_ATTACHMENT_BYTES),
  sha256: z.string().regex(/^[a-f\d]{64}$/),
  path: z.string().min(1).nullable(),
})

export type PolicyContractMetadata = Omit<z.infer<typeof exportedPolicyContract>, 'path'>

export const claimPackageSchema = z.object({
  schema_version: z.literal('1.1'),
  claim_uuid: z.uuid(),
  claim_id: z.string().regex(identifier),
  domain: z.literal('auto'),
  declared_at: z.string().nullable(),
  incident: z.object({
    date: z.string().nullable(),
    location: z.string().nullable(),
    type: z.string().nullable(),
    description: z.string(),
    estimated_amount_eur: z.number().nonnegative().nullable(),
  }),
  estimated_amount_eur: z.number().nonnegative().nullable(),
  currency: z.literal('EUR'),
  reported_by: z.string(),
  original_payload: z.custom<Record<string, unknown> | null>(
    (value) => value === null || (typeof value === 'object' && value !== null && !Array.isArray(value)),
  ),
  policy_id: z.string().nullable(),
  policy: z.object({
    policy_id: z.string(),
    product: z.string(),
    coverage: z.array(z.string()),
    effective_from: calendarDate.nullable(),
    effective_to: calendarDate.nullable(),
    deductible_eur: z.number().nonnegative(),
    contract_ref: z.string().nullable(),
  }).nullable(),
  policy_contract: exportedPolicyContract.nullable(),
  attachments: z.array(exportedAttachment).max(MAX_ATTACHMENTS),
  submission_status: z.enum(['draft', 'submitted']),
  validation_warnings: z.array(z.string()),
  missing_evidence: z.object({
    repair_estimate: z.boolean(),
    unresolved_references: z.array(z.object({
      path: z.string(), filename: z.string(), declaredType: z.string().nullable(), category: exportedAttachment.shape.category,
    })),
  }),
}).refine((value) => {
  if (value.policy_contract && value.policy_contract.contract_ref !== value.policy?.contract_ref) return false
  if (value.submission_status === 'draft') return true
  return Boolean(value.declared_at && z.iso.datetime({ offset: true }).safeParse(value.declared_at).success &&
    value.policy_id && (!value.policy || value.policy.policy_id === value.policy_id) &&
    calendarDate.safeParse(value.incident.date).success && value.incident.description.trim() &&
    value.incident.type && value.reported_by && value.estimated_amount_eur !== null)
}, { message: 'The submitted claim is missing validated data.' })

export function buildClaimPackage(claim: Claim, policy: Policy | null, contract?: PolicyContractMetadata | null) {
  const warnings = getWarnings(claim, policy, claim.attachments, claim.originalPayload)
  const amount = validAmount.test(claim.estimatedAmount.trim()) ? Number(claim.estimatedAmount) : null
  const attachments = claim.attachments.filter((item) => item.status === 'uploaded')
  return claimPackageSchema.parse({
    schema_version: '1.1',
    claim_uuid: claim.id,
    claim_id: claim.claimId,
    domain: 'auto',
    declared_at: claim.declaredAt || null,
    incident: {
      date: claim.incidentDate || null,
      location: claim.incidentLocation || null,
      type: claim.incidentType || null,
      description: claim.incidentDescription,
      estimated_amount_eur: amount,
    },
    estimated_amount_eur: amount,
    currency: 'EUR',
    reported_by: claim.reportedBy,
    original_payload: claim.originalPayload ?? null,
    policy_id: claim.policyId || null,
    policy: policy && {
      policy_id: policy.policyId,
      product: policy.product,
      coverage: policy.coverage,
      effective_from: policy.effectiveFrom,
      effective_to: policy.effectiveTo,
      deductible_eur: policy.deductibleEur,
      contract_ref: policy.contractRef,
    },
    policy_contract: contract ? { ...contract, path: null } : null,
    attachments: attachments.map((item) => ({
      attachment_id: item.id,
      type: item.mime.startsWith('image/') ? 'image' : item.extension,
      path: item.storagePath,
      storage_provider: item.bucket === ATTACHMENT_BUCKET ? 'supabase' : item.bucket === 'demo-samples' ? 'sample' : 'indexeddb',
      storage_bucket: item.bucket,
      storage_path: item.storagePath,
      filename: item.filename,
      category: item.category,
      mime_type: item.mime,
      declared_mime_type: item.declaredMime || null,
      file_extension: item.extension,
      file_size: item.size,
      sha256: item.sha256 || null,
      uploaded_at: item.uploadedAt ?? item.createdAt,
      original_reference: item.originalReference,
    })),
    submission_status: claim.status,
    validation_warnings: [...new Set([...claim.warnings, ...warnings])],
    missing_evidence: {
      repair_estimate: !attachments.some((item) => item.category === 'repair_estimate'),
      unresolved_references: getImportReferences(claim.originalPayload).filter(
        (ref) => !attachments.some((item) => item.originalReference === ref.path),
      ),
    },
  })
}

export function downloadClaimJSON(claim: Claim, policy: Policy | null, contract?: PolicyContractMetadata | null) {
  const blob = new Blob([JSON.stringify(buildClaimPackage(claim, policy, contract), null, 2) + '\n'], { type: 'application/json' })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = (claim.claimId.replace(/[^a-z\d._-]/gi, '_') || 'claim') + '.json'
  link.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}
