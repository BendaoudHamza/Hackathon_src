import { createClient } from '@supabase/supabase-js'
import { isPrivilegedSupabaseKey } from './lib/supabase-key'
import {
  ATTACHMENT_BUCKET,
  MAX_ATTACHMENT_BYTES,
  MAX_ATTACHMENTS,
  attachmentCategories,
  getImportReferences,
  getWarnings,
  inspectAttachment,
  parseClaimImport,
  sha256Bytes,
  validateClaimFields,
} from './domain'
import type { Attachment, AttachmentCategory, Claim, ClaimFields, Policy, PolicyContractMetadata } from './domain'
import claimsFixture from './fixtures/claims.json'
import policyFixture from './fixtures/policies.json'

const localMode = import.meta.env.MODE === 'demo'
const url = localMode ? undefined : import.meta.env.VITE_SUPABASE_URL?.trim()
const clientKey = localMode ? undefined : import.meta.env.VITE_SUPABASE_PUBLISHABLE_KEY?.trim() ||
  import.meta.env.VITE_SUPABASE_ANON_KEY?.trim()
const isDemo = !url && !clientKey

function getConfigurationError() {
  if (isDemo) return null
  if (!url || !clientKey) return 'Configure both the Supabase project URL and publishable client key.'
  if (isPrivilegedSupabaseKey(clientKey)) return 'Use a Supabase publishable or anonymous client key in the browser.'
  try {
    const endpoint = new URL(url)
    const local = ['localhost', '127.0.0.1', '[::1]'].includes(endpoint.hostname)
    if (endpoint.protocol !== 'https:' && !(local && endpoint.protocol === 'http:')) {
      return 'Enter a valid HTTPS Supabase project URL.'
    }
  } catch {
    return 'Enter a valid Supabase project URL.'
  }
  return null
}

export const configurationError = getConfigurationError()
export const supabase = url && clientKey && !configurationError ? createClient(url, clientKey) : null

// Direct access opens the workspace without a sign-in screen: the app signs in with this one
// account itself. Vite puts these values in the browser bundle, so use a dedicated workspace
// account, keep them in frontend/.env.local, and never set them on a public deployment.
const directEmail = import.meta.env.VITE_DIRECT_ACCESS_EMAIL?.trim()
const directPassword = import.meta.env.VITE_DIRECT_ACCESS_PASSWORD
export const directAccess = supabase && directEmail && directPassword
  ? { email: directEmail.toLowerCase(), password: String(directPassword) }
  : null

let directAccessAttempt: Promise<string | null> | null = null

/** Signs in with the direct-access account; resolves to an error message, or null on success. */
export function openDirectAccess(): Promise<string | null> {
  if (!supabase || !directAccess) return Promise.resolve('Direct access is not configured.')
  // React may run the effect twice in development; both calls share one sign-in.
  directAccessAttempt ??= supabase.auth.signInWithPassword(directAccess)
    .then(({ error }) => error?.message ?? null)
    .catch((error: unknown) => error instanceof Error ? error.message : 'The sign-in request failed.')
    .finally(() => { directAccessAttempt = null })
  return directAccessAttempt
}

type Client = NonNullable<typeof supabase>
type SaveDraftInput = {
  id?: string
  fields: ClaimFields
  originalPayload?: unknown
  warnings?: string[]
  expectedUpdatedAt?: string
}

interface PolicyRow {
  policy_id: string
  product: string
  effective_from: string | null
  effective_to: string | null
  coverage: string[]
  deductible_eur: number | string
  contract_ref?: string | null
}

interface PolicyContractRow {
  contract_ref: string
  filename: string
  mime_type: string
  content: string
  checksum: string
  byte_size: number
}

export interface PolicyContract {
  metadata: PolicyContractMetadata
  bytes: ArrayBuffer
}

interface AttachmentRow {
  id: string
  claim_id: string
  original_filename: string
  storage_bucket: string
  storage_path: string
  file_extension: string
  declared_mime_type: string | null
  detected_mime_type: string
  category: AttachmentCategory
  file_size: number
  checksum: string
  upload_status: Attachment['status']
  created_at: string
  updated_at?: string
  original_reference: string | null
}

interface ClaimRow {
  id: string
  claim_id: string
  policy_id: string | null
  requested_policy_id?: string | null
  declared_at: string | null
  incident_date: string | null
  incident_location: string | null
  incident_type: string | null
  incident_description: string | null
  estimated_amount_eur: number | string | null
  currency: string
  reported_by: string | null
  status: Claim['status']
  validation_warnings: string[]
  original_payload: unknown
  draft_fields?: ClaimFields | null
  created_at: string
  updated_at: string
  attachments?: AttachmentRow[]
}

function toPolicy(row: PolicyRow): Policy {
  return {
    policyId: row.policy_id,
    product: row.product,
    effectiveFrom: row.effective_from,
    effectiveTo: row.effective_to,
    coverage: row.coverage,
    deductibleEur: Number(row.deductible_eur),
    contractRef: row.contract_ref ?? null,
  }
}

function toAttachment(row: AttachmentRow): Attachment {
  return {
    id: row.id,
    claimId: row.claim_id,
    filename: row.original_filename,
    bucket: row.storage_bucket,
    storagePath: row.storage_path,
    extension: row.file_extension,
    declaredMime: row.declared_mime_type ?? '',
    mime: row.detected_mime_type,
    category: row.category,
    size: row.file_size,
    sha256: row.checksum,
    status: row.upload_status,
    createdAt: row.created_at,
    uploadedAt: row.upload_status === 'uploaded' ? row.updated_at : undefined,
    originalReference: row.original_reference,
  }
}

function toClaim(row: ClaimRow): Claim {
  const dated = row.declared_at ?? ''
  const fields: ClaimFields = {
    claimId: row.claim_id,
    policyId: row.requested_policy_id ?? row.policy_id ?? '',
    incidentDate: row.incident_date ?? '',
    incidentLocation: row.incident_location ?? '',
    incidentType: row.incident_type ?? '',
    incidentDescription: row.incident_description ?? '',
    estimatedAmount: row.estimated_amount_eur === null ? '' : String(row.estimated_amount_eur),
    currency: row.currency,
    reportedBy: row.reported_by ?? '',
    declaredAt: dated,
    ...(row.status === 'draft' ? row.draft_fields : null),
  }
  return {
    ...fields,
    id: row.id,
    status: row.status,
    createdAt: row.created_at,
    updatedAt: row.updated_at,
    warnings: row.validation_warnings ?? [],
    originalPayload: row.original_payload,
    attachments: (row.attachments ?? []).map(toAttachment).sort((a, b) => a.createdAt.localeCompare(b.createdAt)),
  }
}

function requireClient(): Client {
  if (supabase) return supabase
  throw new Error(configurationError || 'The Supabase client is unavailable.')
}

function serviceError(error: { message: string; code?: string } | null) {
  if (!error) return
  if (error.code === '23505') throw new Error('That claim ID or attachment already exists.')
  throw new Error(error.message)
}

async function getUserId(client: Client) {
  const { data, error } = await client.auth.getUser()
  serviceError(error)
  if (!data.user) throw new Error('Sign in to access your claims.')
  return data.user.id
}

const DEMO_CONTRACT_FILENAME = 'auto-policy-synthetic.md'
const DEMO_CONTRACT_REF = 'data/synthetic-dataset/contracts/' + DEMO_CONTRACT_FILENAME

const localPolicies: Policy[] = [
  ...policyFixture.map((row) => toPolicy({ ...row, contract_ref: DEMO_CONTRACT_REF })),
  {
    policyId: 'POL-SYN-001',
    product: 'Embedded demo policy',
    effectiveFrom: null,
    effectiveTo: null,
    coverage: ['collision_damage'],
    deductibleEur: 300,
    contractRef: DEMO_CONTRACT_REF,
  },
]

const SAMPLE_BUCKET = 'demo-samples'
const LOCAL_BUCKET = 'demo-indexeddb'
const sampleFiles = new Set(['damage-left-side.svg', 'damage-front-bumper.svg', 'damage-rear-view.svg', 'repair-estimate.txt', DEMO_CONTRACT_FILENAME])
const sampleBodies = new Map<string, Promise<Blob>>()

function getSampleBody(filename: string): Promise<Blob> {
  if (!sampleFiles.has(filename)) return Promise.reject(new Error('Unknown demo sample file.'))
  const cached = sampleBodies.get(filename)
  if (cached) return cached
  const result = fetch(import.meta.env.BASE_URL + 'samples/' + filename).then((response) => {
    if (!response.ok || response.headers.get('content-type')?.startsWith('text/html')) {
      throw new Error('This demo attachment is unavailable.')
    }
    return response.blob()
  })
  sampleBodies.set(filename, result)
  result.catch(() => sampleBodies.delete(filename))
  return result
}

let demoFixtures: Promise<Claim[]> | undefined

function getDemoFixtures(): Promise<Claim[]> {
  demoFixtures ??= Promise.all(parseClaimImport(claimsFixture).map(async (sample, index) => {
    const id = '10000000-0000-4000-8000-00000000000' + (index + 1)
    const date = sample.fields.incidentDate + 'T12:00:00.000Z'
    const attachments: Attachment[] = []
    for (const [attachmentIndex, reference] of sample.references.entries()) {
      const extension = reference.filename.split('.').at(-1) || ''
      let body: Blob
      try {
        body = await getSampleBody(reference.filename)
      } catch {
        continue
      }
      attachments.push({
        id: '20000000-0000-4000-8000-0000000000' + (index + 1) + (attachmentIndex + 1),
        claimId: id,
        filename: reference.filename,
        bucket: SAMPLE_BUCKET,
        storagePath: 'samples/' + reference.filename,
        extension,
        declaredMime: reference.declaredType ?? '',
        mime: extension === 'svg' ? 'image/svg+xml' : 'text/plain',
        category: reference.category,
        size: body.size,
        sha256: await sha256Bytes(await body.arrayBuffer()),
        status: 'uploaded',
        createdAt: date,
        originalReference: reference.path,
      })
    }
    return {
      ...sample.fields,
      id,
      status: 'submitted',
      attachments,
      createdAt: date,
      updatedAt: date,
      declaredAt: date,
      warnings: getWarnings(sample.fields, localPolicies.find((policy) => policy.policyId === sample.fields.policyId) ?? null,
        attachments, sample.originalPayload),
      originalPayload: sample.originalPayload,
      fixture: true,
    }
  }))
  return demoFixtures
}

let database: Promise<IDBDatabase> | undefined

function openDemoDatabase(): Promise<IDBDatabase> {
  database ??= new Promise<IDBDatabase>((resolve, reject) => {
    const open = indexedDB.open('vericlaim-demo', 1)
    open.onupgradeneeded = () => {
      open.result.createObjectStore('claims', { keyPath: 'id' })
      open.result.createObjectStore('files')
    }
    open.onsuccess = () => resolve(open.result)
    open.onerror = () => reject(open.error || new Error('Local demo storage is unavailable.'))
    open.onblocked = () => reject(new Error('Close other VeriClaim tabs and retry local storage.'))
  })
  return database
}

function request<T>(operation: IDBRequest<T>): Promise<T> {
  return new Promise((resolve, reject) => {
    operation.onsuccess = () => resolve(operation.result)
    operation.onerror = () => reject(operation.error)
  })
}

async function demoTransaction<T>(stores: string[], mode: IDBTransactionMode, work: (tx: IDBTransaction) => Promise<T>) {
  const db = await openDemoDatabase()
  const transaction = db.transaction(stores, mode)
  const finished = new Promise<void>((resolve, reject) => {
    transaction.oncomplete = () => resolve()
    transaction.onabort = () => reject(transaction.error || new Error('Local storage operation was interrupted.'))
    transaction.onerror = () => reject(transaction.error || new Error('Local storage operation failed.'))
  })
  finished.catch(() => {})
  try {
    const result = await work(transaction)
    await finished
    return result
  } catch (error) {
    try { transaction.abort() } catch { /* transaction already settled */ }
    await finished.catch(() => {})
    throw error
  }
}

async function listClaims(): Promise<Claim[]> {
  if (isDemo) {
    const [persisted, seeded] = await Promise.all([
      demoTransaction(['claims'], 'readonly', (tx) => request<Claim[]>(tx.objectStore('claims').getAll())),
      getDemoFixtures(),
    ])
    return [...persisted, ...seeded].sort((a, b) => b.updatedAt.localeCompare(a.updatedAt))
  }
  const client = requireClient()
  const records: Claim[] = []
  const pageSize = 100
  for (let offset = 0; ; offset += pageSize) {
    const { data, error } = await client.from('claims').select('*, attachments(*)')
      .order('updated_at', { ascending: false }).order('id').range(offset, offset + pageSize - 1)
    serviceError(error)
    const rows = (data ?? []) as ClaimRow[]
    records.push(...rows.map(toClaim))
    if (rows.length < pageSize) return records
  }
}

async function getClaim(id: string): Promise<Claim | null> {
  if (isDemo) {
    const persisted = await demoTransaction(['claims'], 'readonly', (tx) => request<Claim | undefined>(tx.objectStore('claims').get(id)))
    if (persisted) return persisted
    return (await getDemoFixtures()).find((claim) => claim.id === id) ?? null
  }
  const { data, error } = await requireClient().from('claims').select('*, attachments(*)').eq('id', id).maybeSingle()
  serviceError(error)
  return data ? toClaim(data as ClaimRow) : null
}

async function getPolicies(): Promise<Policy[]> {
  if (isDemo) return localPolicies
  const { data, error } = await requireClient().from('policies').select('*').order('policy_id')
  serviceError(error)
  return (data ?? []).map((row) => toPolicy(row as PolicyRow))
}

async function getPolicy(policyId: string): Promise<Policy | null> {
  const id = policyId.trim()
  if (!id) return null
  if (isDemo) return localPolicies.find((policy) => policy.policyId === id) ?? null
  const { data, error } = await requireClient().from('policies').select('*').eq('policy_id', id).maybeSingle()
  serviceError(error)
  return data ? toPolicy(data as PolicyRow) : null
}

async function getPolicyContract(contractRef: string | null): Promise<PolicyContract | null> {
  if (!contractRef) return null
  if (isDemo) {
    if (contractRef !== DEMO_CONTRACT_REF) throw new Error('The catalog contract is unavailable.')
    const bytes = await (await getSampleBody(DEMO_CONTRACT_FILENAME)).arrayBuffer()
    return {
      metadata: {
        contract_ref: contractRef,
        filename: DEMO_CONTRACT_FILENAME,
        mime_type: 'text/markdown',
        file_size: bytes.byteLength,
        sha256: await sha256Bytes(bytes),
      },
      bytes,
    }
  }

  const { data, error } = await requireClient().from('policy_contracts')
    .select('contract_ref, filename, mime_type, content, checksum, byte_size')
    .eq('contract_ref', contractRef).maybeSingle()
  serviceError(error)
  if (!data) throw new Error('The catalog contract is unavailable.')
  const row = data as PolicyContractRow
  if (!Number.isInteger(row.byte_size) || row.byte_size < 1 || row.byte_size > MAX_ATTACHMENT_BYTES ||
      typeof row.content !== 'string' || row.content.length !== row.byte_size * 2 + 2 ||
      !/^\\x[\da-f]+$/i.test(row.content)) {
    throw new Error('The catalog contract does not match its recorded format or size.')
  }
  const bytes = new Uint8Array(row.byte_size)
  for (let index = 0; index < bytes.length; index += 1) {
    bytes[index] = Number.parseInt(row.content.slice(index * 2 + 2, index * 2 + 4), 16)
  }
  if (await sha256Bytes(bytes.buffer) !== row.checksum) {
    throw new Error('The catalog contract does not match its recorded checksum.')
  }
  return {
    metadata: {
      contract_ref: row.contract_ref,
      filename: row.filename,
      mime_type: row.mime_type,
      file_size: row.byte_size,
      sha256: row.checksum,
    },
    bytes: bytes.buffer,
  }
}

function requireDraft(claim: Claim | null | undefined): Claim {
  if (!claim) throw new Error('The claim is unavailable.')
  if (claim.status !== 'draft') throw new Error('Submitted claims are read-only.')
  return claim
}

function assertDraftId(claimId: string) {
  if (!/^[a-z\d][a-z\d._-]{0,79}$/i.test(claimId.trim())) {
    throw new Error('Enter a valid claim ID before saving the draft.')
  }
}

const staleDraft = 'This draft was changed elsewhere. Reopen it from the claims list before saving again.'

function checkDraftRevision(current: Claim | null | undefined, expectedUpdatedAt: string | undefined) {
  if (current) requireDraft(current)
  if (expectedUpdatedAt && current?.updatedAt !== expectedUpdatedAt) throw new Error(staleDraft)
}

function nextLocalUpdate(current?: Claim) {
  const previous = current ? Date.parse(current.updatedAt) : 0
  return new Date(Math.max(Date.now(), previous + 1)).toISOString()
}

async function saveDraft(input: SaveDraftInput): Promise<Claim> {
  assertDraftId(input.fields.claimId)
  const fields = { ...input.fields, claimId: input.fields.claimId.trim(), policyId: input.fields.policyId.trim() }
  const id = input.id || crypto.randomUUID()
  if (isDemo) {
    return demoTransaction(['claims'], 'readwrite', async (tx) => {
      const claims = tx.objectStore('claims')
      const records = await request<Claim[]>(claims.getAll())
      const current = records.find((record) => record.id === id)
      checkDraftRevision(current, input.expectedUpdatedAt)
      if (records.some((record) => record.claimId === fields.claimId && record.id !== id)) {
        throw new Error('That claim ID already exists.')
      }
      const now = nextLocalUpdate(current)
      const claim: Claim = {
        ...fields,
        id,
        status: 'draft',
        attachments: current?.attachments ?? [],
        createdAt: current?.createdAt ?? now,
        updatedAt: now,
        warnings: input.warnings ?? current?.warnings ?? [],
        originalPayload: input.originalPayload === undefined ? current?.originalPayload ?? null : input.originalPayload,
      }
      await request(claims.put(claim))
      return claim
    })
  }
  const client = requireClient()
  const [userId, current, policy] = await Promise.all([
    getUserId(client),
    input.id ? getClaim(id) : Promise.resolve(null),
    getPolicy(fields.policyId),
  ])
  checkDraftRevision(current, input.expectedUpdatedAt)
  const dateIsValid = /^\d{4}-\d{2}-\d{2}$/.test(fields.incidentDate) &&
    Number.isFinite(Date.parse(fields.incidentDate)) &&
    new Date(fields.incidentDate).toISOString().slice(0, 10) === fields.incidentDate
  const body = {
    claim_id: fields.claimId,
    policy_id: policy?.policyId ?? null,
    requested_policy_id: fields.policyId || null,
    incident_date: dateIsValid ? fields.incidentDate : null,
    incident_location: fields.incidentLocation.trim() || null,
    incident_type: ['collision', 'mechanical_failure', 'theft', 'glass_damage', 'other'].includes(fields.incidentType) ?
      fields.incidentType : null,
    incident_description: fields.incidentDescription.trim() || null,
    estimated_amount_eur: /^\d{1,10}(?:\.\d{1,2})?$/.test(fields.estimatedAmount.trim()) ? Number(fields.estimatedAmount) : null,
    currency: 'EUR',
    reported_by: fields.reportedBy.trim() || null,
    original_payload: input.originalPayload === undefined ? current?.originalPayload ?? null : input.originalPayload,
    validation_warnings: input.warnings ?? current?.warnings ?? [],
    draft_fields: fields,
  }
  const query = current
    ? client.from('claims').update(body).eq('id', id).eq('status', 'draft').eq('updated_at', current.updatedAt)
    : client.from('claims').insert({ ...body, id, user_id: userId })
  const { data, error } = await query.select('*, attachments(*)').maybeSingle()
  serviceError(error)
  if (!data) throw new Error(staleDraft)
  return toClaim(data as ClaimRow)
}

function verifySubmission(claim: Claim, policy: Policy | null) {
  const errors = Object.values(validateClaimFields(claim))
  if (errors[0]) throw new Error(errors[0])
  if (!policy) throw new Error('Select a policy from the policy catalog before submitting.')
  if (claim.attachments.some((attachment) => attachment.status !== 'uploaded')) {
    throw new Error('Retry or remove unfinished attachments before submitting.')
  }
  const references = claim.attachments.flatMap((attachment) =>
    attachment.originalReference ? [attachment.originalReference] : [],
  )
  if (new Set(references).size !== references.length) {
    throw new Error('An imported reference has more than one file. Finish the replacement or change its file link.')
  }
}

async function submitClaim(id: string, expectedUpdatedAt?: string): Promise<Claim> {
  const current = await getClaim(id)
  if (!current) throw new Error('The claim is unavailable.')
  if (current.status === 'submitted') return current
  checkDraftRevision(current, expectedUpdatedAt)
  const policy = await getPolicy(current.policyId)
  verifySubmission(current, policy)
  if (isDemo) {
    return demoTransaction(['claims', 'files'], 'readwrite', async (tx) => {
      const claims = tx.objectStore('claims')
      const stored = await request<Claim | undefined>(claims.get(id))
      if (stored?.status === 'submitted') return stored
      const draft = requireDraft(stored)
      checkDraftRevision(draft, expectedUpdatedAt)
      const selectedPolicy = localPolicies.find((record) => record.policyId === draft.policyId) ?? null
      verifySubmission(draft, selectedPolicy)
      for (const item of draft.attachments) {
        const file = await request<Blob | undefined>(tx.objectStore('files').get(item.id))
        if (!file || file.size !== item.size) throw new Error('A supporting file could not be verified: ' + item.filename)
      }
      const now = nextLocalUpdate(draft)
      const submitted: Claim = {
        ...draft,
        status: 'submitted',
        declaredAt: now,
        updatedAt: now,
        warnings: getWarnings(draft, selectedPolicy, draft.attachments, draft.originalPayload),
      }
      await request(claims.put(submitted))
      return submitted
    })
  }
  const { error } = await requireClient().rpc('submit_claim', {
    p_claim_id: id, p_expected_updated_at: expectedUpdatedAt ?? null,
  }).single()
  const updated = await getClaim(id).catch((problem: unknown) => {
    serviceError(error)
    throw problem
  })
  if (updated?.status === 'submitted') return updated
  serviceError(error)
  throw new Error('Could not confirm the submitted claim. Reload and retry.')
}

function attachmentCandidate(
  claim: Claim,
  file: File,
  detected: Awaited<ReturnType<typeof inspectAttachment>>,
  category: AttachmentCategory,
  reference: string | null,
  existing: Attachment | undefined,
  replacementId?: string,
  clientAttachmentId?: string,
) {
  if (existing?.status === 'uploaded') throw new Error('This file is already attached to the claim.')
  if (existing?.status === 'deleting') throw new Error('Finish removing this attachment before uploading it again.')
  if (claim.attachments.length >= MAX_ATTACHMENTS && !existing) throw new Error('A claim may have up to 20 attachments.')
  if (!Object.hasOwn(attachmentCategories, category)) throw new Error('Choose a valid attachment category.')
  assertReferenceAvailable(claim, reference, existing?.id, replacementId)
  const id = existing?.id ?? clientAttachmentId ?? crypto.randomUUID()
  return {
    id,
    claimId: claim.id,
    filename: file.name,
    extension: detected.extension,
    declaredMime: file.type,
    mime: detected.mime,
    category,
    size: file.size,
    sha256: detected.sha256,
    createdAt: existing?.createdAt ?? new Date().toISOString(),
    originalReference: reference,
  }
}

function uploadedRetry(
  existing: Attachment | undefined, clientAttachmentId: string | undefined,
  category: AttachmentCategory, reference: string | null,
) {
  return existing?.status === 'uploaded' && existing.id === clientAttachmentId &&
    existing.category === category && existing.originalReference === reference
}

function assertReferenceAvailable(claim: Claim, reference: string | null, ...ignored: (string | undefined)[]) {
  if (!reference) return
  if (!getImportReferences(claim.originalPayload).some((item) => item.path === reference)) {
    throw new Error('Choose an attachment reference from the imported claim.')
  }
  if (claim.attachments.some((item) => !ignored.includes(item.id) && item.originalReference === reference)) {
    throw new Error('This imported attachment reference already has a file.')
  }
}

async function uploadAttachment(
  claimId: string, file: File, category: AttachmentCategory, originalReference?: string | null, replacementId?: string,
  clientAttachmentId?: string,
): Promise<Attachment> {
  const detected = await inspectAttachment(file)
  const reference = originalReference || null
  if (isDemo) {
    return demoTransaction(['claims', 'files'], 'readwrite', async (tx) => {
      const claims = tx.objectStore('claims')
      const claim = requireDraft(await request<Claim | undefined>(claims.get(claimId)))
      const existing = claim.attachments.find((item) => item.sha256 === detected.sha256)
      if (existing && uploadedRetry(existing, clientAttachmentId, category, reference)) return existing
      const data = attachmentCandidate(claim, file, detected, category, reference, existing, replacementId, clientAttachmentId)
      if (await request(tx.objectStore('files').getKey(data.id))) throw new Error('This upload identifier is already in use.')
      const record: Attachment = {
        ...data,
        bucket: LOCAL_BUCKET,
        storagePath: claim.id + '/' + category + '/' + data.id + '.' + data.extension,
        status: 'uploaded',
      }
      await request(tx.objectStore('files').put(detected.body, record.id))
      await request(claims.put({
        ...claim, updatedAt: nextLocalUpdate(claim), attachments: [...claim.attachments, record],
      }))
      return record
    })
  }
  const client = requireClient()
  const [ownerId, incoming] = await Promise.all([getUserId(client), getClaim(claimId)])
  const claim = requireDraft(incoming)
  const existing = claim.attachments.find((item) => item.sha256 === detected.sha256)
  if (existing && uploadedRetry(existing, clientAttachmentId, category, reference)) return existing
  const data = attachmentCandidate(claim, file, detected, category, reference, existing, replacementId, clientAttachmentId)
  const record: Attachment = {
    ...data,
    bucket: ATTACHMENT_BUCKET,
    storagePath: existing?.storagePath ?? [ownerId, claim.id, category, data.id + '.' + data.extension].join('/'),
    status: 'pending',
  }
  if (existing) {
    const { error } = await client.from('attachments').update({
      upload_status: 'pending', category, original_reference: reference,
    }).eq('id', record.id)
    serviceError(error)
  } else {
    const { error } = await client.from('attachments').insert({
      id: record.id, claim_id: claim.id, original_filename: record.filename,
      storage_bucket: record.bucket, storage_path: record.storagePath, file_extension: record.extension,
      declared_mime_type: record.declaredMime, detected_mime_type: record.mime,
      category, file_size: record.size, checksum: record.sha256, upload_status: 'pending',
      original_reference: record.originalReference,
    })
    serviceError(error)
  }
  const bucket = client.storage.from(record.bucket)
  try {
    const { error: uploadError } = await bucket.upload(record.storagePath, detected.body, {
      contentType: record.mime, upsert: false,
    })
    if (uploadError) {
      if (!existing) throw new Error(uploadError.message)
      const { data: stored, error: downloadError } = await bucket.download(record.storagePath)
      if (downloadError || !stored || stored.size !== file.size) throw new Error(uploadError.message)
      const checksum = await sha256Bytes(await stored.arrayBuffer())
      if (checksum !== record.sha256) throw new Error('The stored attachment differs from the retry file.')
    }
    const { data: uploaded, error } = await client.from('attachments').update({ upload_status: 'uploaded' })
      .eq('id', record.id).select('*').single()
    serviceError(error)
    return toAttachment(uploaded as AttachmentRow)
  } catch (error) {
    const { data: settled } = await client.from('attachments').select('*').eq('id', record.id).maybeSingle()
    if (settled?.upload_status === 'uploaded') return toAttachment(settled as AttachmentRow)
    await client.from('attachments').update({ upload_status: 'failed' }).eq('id', record.id).eq('upload_status', 'pending')
    throw error
  }
}

async function removeAttachment(attachment: Attachment): Promise<void> {
  if (isDemo) {
    await demoTransaction(['claims', 'files'], 'readwrite', async (tx) => {
      const claims = tx.objectStore('claims')
      const claim = requireDraft(await request<Claim | undefined>(claims.get(attachment.claimId)))
      const saved = claim.attachments.find((item) => item.id === attachment.id)
      if (!saved) return
      await request(tx.objectStore('files').delete(saved.id))
      await request(claims.put({
        ...claim, updatedAt: nextLocalUpdate(claim), attachments: claim.attachments.filter((item) => item.id !== saved.id),
      }))
    })
    return
  }
  const client = requireClient()
  const claim = requireDraft(await getClaim(attachment.claimId))
  const saved = claim.attachments.find((item) => item.id === attachment.id)
  if (!saved) return
  const { data: removing, error: stateError } = await client.from('attachments')
    .update({ upload_status: 'deleting' }).eq('id', saved.id).select('id').maybeSingle()
  serviceError(stateError)
  if (!removing) {
    const latest = await getClaim(attachment.claimId)
    if (latest?.attachments.some((file) => file.id === saved.id)) throw new Error('The file could not be marked for removal.')
    return
  }
  const { error: storageError } = await client.storage.from(saved.bucket).remove([saved.storagePath])
  if (storageError) throw new Error(storageError.message)
  const { data: deleted, error } = await client.from('attachments').delete().eq('id', saved.id).select('id').maybeSingle()
  serviceError(error)
  if (!deleted && (await getClaim(attachment.claimId))?.attachments.some((file) => file.id === saved.id)) {
    throw new Error('The stored file was removed, but its record remains. Retry removal.')
  }
}

async function updateAttachmentReference(attachment: Attachment, reference: string | null): Promise<Attachment> {
  if (isDemo) {
    return demoTransaction(['claims'], 'readwrite', async (tx) => {
      const claims = tx.objectStore('claims')
      const claim = requireDraft(await request<Claim | undefined>(claims.get(attachment.claimId)))
      const stored = claim.attachments.find((item) => item.id === attachment.id)
      if (!stored || stored.status !== 'uploaded') throw new Error('A file must be uploaded before linking it.')
      assertReferenceAvailable(claim, reference, attachment.id)
      const changed = { ...stored, originalReference: reference }
      await request(claims.put({
        ...claim,
        updatedAt: nextLocalUpdate(claim),
        attachments: claim.attachments.map((item) => item.id === changed.id ? changed : item),
      }))
      return changed
    })
  }
  const claim = requireDraft(await getClaim(attachment.claimId))
  assertReferenceAvailable(claim, reference, attachment.id)
  const { data, error } = await requireClient().from('attachments')
    .update({ original_reference: reference }).eq('id', attachment.id).eq('claim_id', claim.id)
    .eq('upload_status', 'uploaded').select('*').single()
  serviceError(error)
  return toAttachment(data as AttachmentRow)
}

async function getAttachmentPreview(attachment: Attachment): Promise<Blob> {
  if (attachment.status !== 'uploaded') throw new Error('The file is not available until upload succeeds.')
  let body: Blob | undefined
  if (isDemo) {
    body = attachment.bucket === SAMPLE_BUCKET
      ? await getSampleBody(attachment.filename)
      : await demoTransaction(['files'], 'readonly', (tx) => request<Blob | undefined>(
        tx.objectStore('files').get(attachment.id),
      ))
  } else {
    const { data, error } = await requireClient().storage.from(attachment.bucket).download(attachment.storagePath)
    serviceError(error)
    body = data ?? undefined
  }
  if (!body) throw new Error('The stored file was not found.')
  if (body.size !== attachment.size || (attachment.sha256 && await sha256Bytes(await body.arrayBuffer()) !== attachment.sha256)) {
    throw new Error('The stored file does not match its recorded size or checksum.')
  }
  return body.slice(0, body.size, attachment.mime)
}

export const store = {
  isDemo,
  listClaims,
  getClaim,
  getPolicies,
  getPolicy,
  getPolicyContract,
  saveDraft,
  submitClaim,
  uploadAttachment,
  removeAttachment,
  updateAttachmentReference,
  getAttachmentPreview,
}
