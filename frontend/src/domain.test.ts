import { describe, expect, it } from 'vitest'
import {
  ATTACHMENT_BUCKET,
  buildClaimPackage,
  claimPackageSchema,
  getWarnings,
  inspectAttachment,
  parseClaimImport,
  suggestCategory,
  validateClaimFields,
} from './domain'
import type { Attachment, Claim, Policy } from './domain'
import claims from './fixtures/claims.json'
import sample from './fixtures/sample-claim.json'

const first = parseClaimImport(claims)[0]
const policy: Policy = {
  policyId: 'POL-SYN-AUTO-001',
  product: 'auto-premium',
  effectiveFrom: '2026-01-01',
  effectiveTo: '2026-12-31',
  coverage: ['collision_damage', 'theft', 'glass'],
  deductibleEur: 300,
  contractRef: 'auto-policy-synthetic.md',
}
const attachment: Attachment = {
  id: '10000000-0000-4000-8000-000000000002',
  claimId: '10000000-0000-4000-8000-000000000001',
  filename: 'repair-estimate.txt',
  bucket: ATTACHMENT_BUCKET,
  storagePath: 'owner/claim/repair_estimate/attachment.txt',
  extension: 'txt',
  declaredMime: 'text/plain',
  mime: 'text/plain',
  category: 'repair_estimate',
  size: 40,
  sha256: 'a'.repeat(64),
  status: 'uploaded',
  createdAt: '2026-11-18T00:00:00.000Z',
  originalReference: '../sample-claim/repair-estimate.txt',
}
const record: Claim = {
  ...first.fields,
  id: attachment.claimId,
  status: 'submitted',
  declaredAt: '2026-11-18T00:00:00.000Z',
  createdAt: '2026-11-18T00:00:00.000Z',
  updatedAt: '2026-11-18T00:00:00.000Z',
  warnings: [],
  originalPayload: first.originalPayload,
  attachments: [attachment],
}

describe('claim import', () => {
  it('normalizes all four numbered cases from a JSON file', () => {
    const result = parseClaimImport(JSON.stringify(claims))
    expect(result.map((claim) => claim.fields.claimId)).toEqual([
      'CLM-SYN-001', 'CLM-SYN-002', 'CLM-SYN-003', 'CLM-SYN-004',
    ])
    expect(result[0].fields).toMatchObject({ policyId: 'POL-SYN-AUTO-001', estimatedAmount: '1850' })
  })

  it('keeps the embedded demo policy ID and the original PDF-to-TXT reference', () => {
    const [result] = parseClaimImport(sample)
    expect(result.fields.policyId).toBe('POL-SYN-001')
    expect(result.fields.estimatedAmount).toBe('1850')
    expect(result.references.find((ref) => ref.filename === 'repair-estimate.txt')).toMatchObject({
      declaredType: 'pdf',
      category: 'repair_estimate',
    })
    expect(result.originalPayload).toBe(sample)
  })

  it('retains path strings as unresolved metadata without interpreting them as uploads', () => {
    const [result] = parseClaimImport({ ...claims[0], attachments: ['C:\\private\\repair-estimate.txt'] })
    expect(result.references[0]).toMatchObject({
      path: 'C:\\private\\repair-estimate.txt',
      filename: 'repair-estimate.txt',
    })
    expect(getWarnings(result.fields, policy, [], result.originalPayload)).toHaveLength(2)
  })
})

describe('validation and export', () => {
  it('checks invalid dates, impossible timelines, empty descriptions, and amounts', () => {
    expect(validateClaimFields(first.fields)).toEqual({})
    expect(validateClaimFields({
      ...first.fields,
      incidentDate: '2026-11-31',
      estimatedAmount: '-10.25',
      incidentDescription: '  ',
    })).toMatchObject({
      incidentDate: expect.any(String), estimatedAmount: expect.any(String), incidentDescription: expect.any(String),
    })
    expect(validateClaimFields({ ...first.fields, declaredAt: '2026-11-01T00:00:00.000Z' })).toHaveProperty('incidentDate')
    expect(validateClaimFields({ ...first.fields, declaredAt: 'invalid' })).toHaveProperty('declaredAt')
  })

  it('serializes a Python-readable package with typed data and stable storage references', () => {
    const original = { ...claims[0], organizer_context: { nested: [1, { flag: true }], tag: null } }
    const json = buildClaimPackage({ ...record, originalPayload: original }, policy, {
      contract_ref: policy.contractRef!,
      filename: 'auto-policy-synthetic.md',
      mime_type: 'text/markdown',
      file_size: 128,
      sha256: 'd'.repeat(64),
    })
    expect(claimPackageSchema.safeParse(json).success).toBe(true)
    expect(json).toMatchObject({
      schema_version: '1.1', claim_id: 'CLM-SYN-001', policy_id: 'POL-SYN-AUTO-001', estimated_amount_eur: 1850,
      incident: { type: 'collision', date: '2026-11-17', estimated_amount_eur: 1850 },
      policy: { deductible_eur: 300 }, missing_evidence: { repair_estimate: false },
      policy_contract: { contract_ref: policy.contractRef, path: null },
    })
    expect(json.original_payload).toEqual(original)
    expect(json.attachments[0]).toMatchObject({
      path: attachment.storagePath, storage_provider: 'supabase', mime_type: 'text/plain',
      category: 'repair_estimate', sha256: attachment.sha256,
    })
    expect(json.missing_evidence.unresolved_references).toEqual([
      expect.objectContaining({ filename: 'damage-left-side.svg' }),
    ])
  })

  it('reports missing estimates instead of inferring a fraud result', () => {
    const json = buildClaimPackage({ ...record, attachments: [] }, policy)
    expect(json.attachments).toEqual([])
    expect(json.missing_evidence.repair_estimate).toBe(true)
    expect(json.validation_warnings[0]).toMatch(/Repair estimate missing/)
    expect(json).not.toHaveProperty('fraud_score')
  })
})

describe('file inspection', () => {
  it('suggests evidence purpose separately from the shared image MIME type', () => {
    const mime = { type: 'image/png' }
    expect(suggestCategory(new File([], 'vehicle-damage.png', mime))).toBe('vehicle_photo')
    expect(suggestCategory(new File([], 'devis.png', mime))).toBe('repair_estimate')
    expect(suggestCategory(new File([], 'police-assurance.png', mime))).toBe('policy_document')
  })

  it('checks the bytes and records a checksum', async () => {
    const inspected = await inspectAttachment(new File(['Total 1850 EUR'], 'estimate.txt', { type: 'application/pdf' }))
    expect(inspected).toMatchObject({ mime: 'text/plain', extension: 'txt', sha256: expect.stringMatching(/^[\da-f]{64}$/) })
    expect(await inspected.body.text()).toBe('Total 1850 EUR')
  })

  it('rejects incorrect extensions, malformed JSON, and disallowed file types', async () => {
    await expect(inspectAttachment(new File(['spoofed'], 'estimate.pdf', { type: 'application/pdf' }))).rejects.toThrow(/contents/)
    await expect(inspectAttachment(new File(['{'], 'claim.json'))).rejects.toThrow(/invalid JSON/)
    await expect(inspectAttachment(new File(['content'], 'page.html'))).rejects.toThrow(/Choose a PDF/)
  })
})
