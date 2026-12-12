import { execFile } from 'node:child_process'
import { randomUUID } from 'node:crypto'
import { writeFile } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'
import { promisify } from 'node:util'
import { expect, test, type Page } from '@playwright/test'

const root = fileURLToPath(new URL('../../', import.meta.url))
const fixturePath = (name: string) => fileURLToPath(new URL('../../data/raw/ocr-smoke/' + name, import.meta.url))
const execute = promisify(execFile)
const processClaim = (uuid: string) => execute(process.env.VERICLAIM_TEST_PYTHON ?? 'python',
  ['-m', 'backend.evidence_worker', '--once', '--claim-id', uuid], { cwd: root, timeout: 120_000 })

type Item = {
  evidence_id: string
  source_ref: string
  attributes: { field: string; value: unknown; attachment_id: string; method: string; location: object }
}

async function openEvidenceExplorer(page: Page) {
  // The explorer starts folded once the claim has a recommendation.
  const folded = page.locator('#evidence-detail:not([open]) > summary')
  if (await folded.count()) await folded.click()
}

async function continueTo(page: Page, heading: string) {
  await page.getByRole('button', { name: 'Continue', exact: true }).click()
  await expect(page.getByRole('heading', { name: heading, exact: true })).toBeVisible()
}

const scenarios = [
  { name: 'same totals', declaration: 'accident-declaration.png', estimate: 'repair-estimate-1850.png', amount: 1850 },
  { name: 'different totals', declaration: 'accident-declaration.png', estimate: 'repair-estimate-2150.png', amount: 2150 },
  { name: 'PDFs and a vehicle photo', declaration: 'accident-declaration-scan.pdf', estimate: 'repair-estimate-text.pdf', amount: 2150, car: true },
  { name: 'unreadable estimate', declaration: 'accident-declaration.png', estimate: 'repair-estimate-unreadable.png', amount: null },
]

for (const scenario of scenarios) {
  test(scenario.name, async ({ page }, info) => {
    const email = process.env.VERICLAIM_TEST_EMAIL
    const password = process.env.VERICLAIM_TEST_PASSWORD
    if (!email || !password) throw new Error('Set the credentials for a dedicated Supabase test investigator.')
    await page.goto('/')
    await page.getByLabel('Email address', { exact: true }).fill(email)
    await page.getByLabel('Password', { exact: true }).fill(password)
    await page.getByRole('button', { name: 'Sign in', exact: true }).click()
    await expect(page.getByRole('heading', { name: 'Sign in to your workspace' })).toBeHidden()

    const claimId = 'CLM-OCR-' + randomUUID().slice(0, 12)
    await page.goto('/new')
    await page.getByLabel('Claim ID', { exact: true }).fill(claimId)
    await page.getByLabel('Incident date', { exact: true }).fill('2026-11-17')
    await page.getByLabel('Incident type', { exact: true }).selectOption('collision')
    await page.getByLabel('Incident location', { exact: true }).fill('Synthetic parking lot')
    await page.getByLabel('Reported by', { exact: true }).selectOption('policyholder')
    await page.getByLabel('Estimated amount', { exact: true }).fill('1850')
    await page.getByLabel('Incident description', { exact: true }).fill('Synthetic OCR test')
    await continueTo(page, 'Insurance policy')
    await page.getByLabel('Policy ID', { exact: true }).fill('POL-SYN-AUTO-001')
    await expect(page.getByText('Policy found', { exact: true })).toBeVisible()
    await continueTo(page, 'Supporting evidence')
    const files = new Map([
      [scenario.declaration, 'accident_declaration'],
      [scenario.estimate, 'repair_estimate'],
    ])
    if (scenario.car) files.set('vehicle-photo.png', 'vehicle_photo')
    await page.getByLabel('Select supporting evidence files').setInputFiles([...files.keys()].map(fixturePath))
    for (const [name, category] of files) {
      await page.locator('.intake-file-row', { hasText: name }).getByRole('combobox', { name: 'Category' }).selectOption(category)
    }
    await page.getByRole('button', { name: `Upload files (${files.size})`, exact: true }).click()
    await expect(page.getByText('Stored', { exact: true })).toHaveCount(files.size)
    await continueTo(page, 'Review and submit')
    await page.getByRole('button', { name: 'Submit claim', exact: true }).click()
    await expect(page.getByRole('heading', { name: claimId })).toBeVisible()
    const uuid = new URL(page.url()).pathname.split('/').at(-1)!
    expect(uuid).toMatch(/^[a-f\d-]{36}$/)
    await processClaim(uuid)
    await page.reload()
    await expect(page.getByText('Evidence saved', { exact: true })).toBeVisible({ timeout: 20_000 })
    await openEvidenceExplorer(page)
    await page.getByText('EvidenceStore JSON', { exact: true }).click()
    const json = page.getByLabel('EvidenceStore JSON', { exact: true })
    const saved = JSON.parse(await json.innerText()) as { evidences: Item[] }
    const declared = saved.evidences.find((item) => item.attributes.field === 'reported_claim_amount')
    const estimate = saved.evidences.find((item) => item.attributes.field === 'repair_estimate_total')
    expect(declared).toMatchObject({ source_ref: scenario.declaration,
      attributes: { value: { amount: 1850, currency: 'EUR' }, method: 'paddleocr' } })
    expect(declared?.attributes.location).toHaveProperty('bbox')
    expect(saved.evidences.some((item) => item.attributes.field === 'reported_accident_date')).toBe(true)
    if (scenario.amount) {
      expect(estimate).toMatchObject({ source_ref: scenario.estimate,
        attributes: { value: { amount: scenario.amount, currency: 'EUR' },
          method: scenario.car ? 'direct_pdf_text' : 'paddleocr' } })
      expect(estimate?.evidence_id).not.toBe(declared?.evidence_id)
      expect(estimate?.attributes.attachment_id).not.toBe(declared?.attributes.attachment_id)
    } else {
      expect(estimate).toBeUndefined()
      await expect(page.getByText(/Repair Estimate Total.*Unreadable/i)).toBeVisible()
    }
    await page.getByText('Document readers', { exact: true }).click()
    const routes = await page.locator('details').filter({ hasText: 'Document readers' }).locator('li').allTextContents()
    if (scenario.car) {
      expect(routes.some((route) => /vehicle-photo\.png.*Vision pending.*Vision handoff/i.test(route))).toBe(true)
      expect(declared?.attributes.location).toHaveProperty('page', 1)
    }
    const retry = await processClaim(uuid)
    expect(retry.stdout).toContain('No queued extraction.')
    await page.reload()
    await expect(page.getByText('Evidence saved', { exact: true })).toBeVisible({ timeout: 20_000 })
    await openEvidenceExplorer(page)
    await page.getByText('EvidenceStore JSON', { exact: true }).click()
    const reloaded = JSON.parse(await json.innerText()) as { evidences: Item[] }
    expect(reloaded.evidences.map((item) => item.evidence_id).sort())
      .toEqual(saved.evidences.map((item) => item.evidence_id).sort())
    await writeFile(info.outputPath('evidence-readback.json'), JSON.stringify({ uuid, claimId, routes, ...saved }, null, 2))
  })
}
