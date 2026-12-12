import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { readFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { resolve } from 'node:path';

// This PostgreSQL test uses a minimal Supabase metadata shim. It does not run
// the Storage HTTP API, Auth server or Realtime service.
const runtimeDirectory = process.argv[2];
if (!runtimeDirectory) throw new Error('Pass the directory where @electric-sql/pglite is installed.');
const requireRuntime = createRequire(resolve(runtimeDirectory, 'package.json'));
const { PGlite } = requireRuntime('@electric-sql/pglite');
const db = new PGlite();

const owner = '11111111-1111-4111-8111-111111111111';
const other = '22222222-2222-4222-8222-222222222222';
const claim = '33333333-3333-4333-8333-333333333333';
const reserve = '44444444-4444-4444-8444-444444444444';
const estimate = '55555555-5555-4555-8555-555555555555';
const declaration = '66666666-6666-4666-8666-666666666666';
const extra = '77777777-7777-4777-8777-777777777777';
const policyDocument = '88888888-8888-4888-8888-888888888888';
const estimatePath = `${owner}/${claim}/repair_estimate/${estimate}.txt`;
const declarationPath = `${owner}/${claim}/accident_declaration/${declaration}.pdf`;
const extraPath = `${owner}/${claim}/supporting_document/${extra}.json`;
const policyDocumentPath = `${owner}/${claim}/policy_document/${policyDocument}.png`;
const count = async (sql, params) => Number((await db.query(sql, params)).rows[0].count);
const denied = (action, code) => assert.rejects(action, { code });

async function asUser(userId) {
  await db.exec('reset role; set role authenticated;');
  await db.query("select set_config('request.jwt.claim.sub', $1, false)", [userId]);
}

async function insertDraft(id, reference) {
  return db.query(`insert into public.claims (
     id, claim_id, policy_id, requested_policy_id, incident_date,
     incident_type, incident_description, estimated_amount_eur, reported_by
   ) values ($1, $2, 'POL-SYN-AUTO-001', 'POL-SYN-AUTO-001', '2026-11-17',
     'collision', 'Synthetic parking impact', 1850.00, 'policyholder')`, [id, reference]);
}

async function reserveAttachment(id, path, category, extension, mime) {
  return db.query(`insert into public.attachments (
    id, claim_id, original_filename, storage_path, category, file_extension, detected_mime_type, file_size, checksum
  ) values ($1, $2, $3, $4, $5, $6, $7, 124, case when $5 = 'repair_estimate' then repeat('0', 64) else null end)`, [id, claim, `demo.${extension}`, path, category, extension, mime]);
}

try {
  await db.exec(`
    create role anon;
    create role authenticated;
    create role service_role bypassrls;
    create schema auth;
    create schema storage;
    grant usage on schema auth, storage to authenticated, anon;
    create table auth.users (id uuid primary key, raw_user_meta_data jsonb default '{}');
    create function auth.uid() returns uuid language sql stable as $$
      select nullif(current_setting('request.jwt.claim.sub', true), '')::uuid
    $$;
    create table storage.buckets (
      id text primary key, name text not null, public boolean not null,
      file_size_limit bigint, allowed_mime_types text[]
    );
    create table storage.objects (
      id uuid primary key default gen_random_uuid(),
      bucket_id text references storage.buckets(id), name text not null, metadata jsonb,
      unique (bucket_id, name)
    );
    alter table storage.objects enable row level security;
    grant select, insert, update, delete on storage.objects to authenticated;
  `);
  await db.exec(await readFile(new URL('../migrations/202612100001_vericlaim_intake.sql', import.meta.url), 'utf8'));
  await db.exec(await readFile(new URL('../migrations/202612110001_vericlaim_policy_contracts.sql', import.meta.url), 'utf8'));
  await db.exec(await readFile(new URL('../migrations/202612110002_vericlaim_evidence.sql', import.meta.url), 'utf8'));
  await db.exec(await readFile(new URL('../migrations/202612110003_vericlaim_publish_evidence.sql', import.meta.url), 'utf8'));
  await db.exec(await readFile(new URL('../migrations/202612110004_vericlaim_evidence_jobs.sql', import.meta.url), 'utf8'));
  await db.exec(await readFile(new URL('../seed.sql', import.meta.url), 'utf8'));
  await db.query(`insert into auth.users (id, raw_user_meta_data) values ($1, '{"display_name":"Demo investigator"}'), ($2, '{}')`, [owner, other]);
  const bucket = (await db.query(`select public, file_size_limit from storage.buckets where id='claim-attachments'`)).rows[0];
  assert.equal(bucket.public, false);
  assert.equal(Number(bucket.file_size_limit), 20 * 1024 * 1024);

  await asUser(owner);
  assert.equal(await count('select count(*) from public.profiles'), 1);
  assert.equal(await count('select count(*) from public.policies'), 5);
  await denied(() => db.exec(`update public.profiles set role='administrator'`), '42501');
  await denied(() => db.exec(`update public.policies set deductible_eur=0`), '42501');
  const catalogContract = (await db.query(`select c.filename, c.mime_type, c.checksum, c.byte_size,
      convert_from(c.content, 'UTF8') as content
    from public.policies as p join public.policy_contracts as c on c.contract_ref = p.contract_ref
    where p.policy_id='POL-SYN-AUTO-001'`)).rows[0];
  const expectedContract = (await readFile(new URL(
    '../../data/synthetic-dataset/contracts/auto-policy-synthetic.md', import.meta.url,
  ), 'utf8')).replaceAll('\r\n', '\n');
  assert.deepEqual(catalogContract, {
    filename: 'auto-policy-synthetic.md',
    mime_type: 'text/markdown',
    content: expectedContract,
    checksum: createHash('sha256').update(expectedContract).digest('hex'),
    byte_size: Buffer.byteLength(expectedContract),
  });
  await denied(() => db.exec(`update public.policy_contracts set content=''::bytea`), '42501');

  await insertDraft(claim, 'CLM-SQL-001');
  await denied(() => insertDraft(reserve, 'CLM-SQL-001'), '23505');
  await denied(() => db.exec(`update public.claims set status='submitted', submitted_at=now(), declared_at=now()`), '42501');
  await denied(() => reserveAttachment(estimate, declarationPath, 'repair_estimate', 'txt', 'text/plain'), '23514');
  await denied(() => reserveAttachment(estimate, estimatePath, 'repair_estimate', 'txt', 'application/pdf'), '23514');
  await reserveAttachment(estimate, estimatePath, 'repair_estimate', 'txt', 'text/plain');
  await reserveAttachment(declaration, declarationPath, 'accident_declaration', 'pdf', 'application/pdf');
  await denied(() => db.query(`update public.attachments set upload_status='uploaded' where id=$1`, [estimate]), '23514');
  await denied(() => db.query('select * from public.submit_claim($1)', [claim]), '23514');
  await denied(() => db.exec(`insert into storage.objects (bucket_id, name) values ('claim-attachments','arbitrary.txt')`), '42501');

  await db.query(`insert into storage.objects (bucket_id, name, metadata)
    values ('claim-attachments',$1,'{"size":124,"mimetype":"text/plain; charset=utf-8"}'),
           ('claim-attachments',$2,'{"size":124,"mimetype":"application/pdf"}')`, [estimatePath, declarationPath]);
  await db.exec(`update public.attachments set upload_status='uploaded'`);
  assert.equal(await count('select count(*) from storage.objects'), 2);
  assert.equal((await db.query('delete from storage.objects where name=$1', [estimatePath])).affectedRows, 0);

  await reserveAttachment(extra, extraPath, 'supporting_document', 'json', 'application/json');
  await db.query(`insert into storage.objects (bucket_id, name, metadata)
    values ('claim-attachments',$1,'{"size":100,"mimetype":"application/json"}')`, [extraPath]);
  await denied(() => db.query(`update public.attachments set upload_status='uploaded' where id=$1`, [extra]), '23514');
  await db.query(`update public.attachments set upload_status='deleting' where id=$1`, [extra]);
  await denied(() => db.query('select * from public.submit_claim($1)', [claim]), '23514');
  await denied(() => db.query('delete from public.attachments where id=$1', [extra]), '23514');
  assert.equal((await db.query('delete from storage.objects where name=$1', [extraPath])).affectedRows, 1);
  assert.equal((await db.query('delete from public.attachments where id=$1', [extra])).affectedRows, 1);

  await reserveAttachment(policyDocument, policyDocumentPath, 'policy_document', 'png', 'image/png');
  await db.query(`insert into storage.objects (bucket_id, name, metadata)
    values ('claim-attachments',$1,'{"size":124,"mimetype":"image/png"}')`, [policyDocumentPath]);
  await db.query(`update public.attachments set upload_status='uploaded' where id=$1`, [policyDocument]);

  await asUser(other);
  assert.equal(await count('select count(*) from public.policy_contracts'), 1);
  assert.equal(await count('select count(*) from public.claims'), 0);
  assert.equal(await count('select count(*) from public.attachments'), 0);
  assert.equal(await count('select count(*) from storage.objects'), 0);
  await denied(() => db.query('select * from public.submit_claim($1)', [claim]), '42501');
  await insertDraft(reserve, 'CLM-SQL-001');

  await asUser(owner);
  await denied(() => db.query(`select * from public.submit_claim($1, '2000-01-01')`, [claim]), '40001');
  await db.query(`update public.attachments set original_reference='same.txt' where claim_id=$1`, [claim]);
  await denied(() => db.query('select * from public.submit_claim($1)', [claim]), '23514');
  await db.query(`update public.attachments set original_reference=null where claim_id=$1`, [claim]);
  const result = (await db.query('select * from public.submit_claim($1, (select updated_at from public.claims where id=$1))', [claim])).rows[0];
  const retry = (await db.query('select * from public.submit_claim($1)', [claim])).rows[0];
  assert.equal(result.status, 'submitted');
  assert.equal(String(retry.submitted_at), String(result.submitted_at));
  assert.deepEqual(result.validation_warnings, []);
  assert.equal(await count('select count(*) from storage.objects'), 3);
  assert.equal(await count(`select count(*) from public.attachments
    where claim_id=$1 and category='policy_document' and detected_mime_type='image/png' and upload_status='uploaded'`,
    [claim]), 1);
  assert.equal((await db.query(`update public.attachments set upload_status='deleting' where id=$1`, [estimate])).affectedRows, 0);
  await denied(() => db.query(`insert into public.investigations (claim_id,status) values ($1,'completed')`, [claim]), '42501');

  await db.exec('reset role; set role service_role;');
  assert.equal(await count('select count(*) from public.claims'), 2);
  await db.query(`insert into public.investigations (claim_id,status,result) values ($1,'queued',null)`, [claim]);
  const firstRun = (await db.query('insert into public.investigation_runs (claim_id) values ($1) returning run_id', [claim])).rows[0].run_id;
  const nextRun = (await db.query('insert into public.investigation_runs (claim_id) values ($1) returning run_id', [claim])).rows[0].run_id;
  await db.query(`insert into public.evidence
    (run_id,claim_id,evidence_id,kind,field,value,source_type,source_ref,attachment_id,location,summary,method)
    values
      ($1,$3,'ev-declared','observation','declared_amount','{"amount":1850,"currency":"EUR"}','claim','CLM-SQL-001',null,'{"json_pointer":"/estimated_amount_eur"}','Declared 1850 EUR','parsed_claim'),
      ($1,$3,'ev-estimate','observation','repair_estimate_total','{"amount":1850,"currency":"EUR"}','document','repair-estimate.txt',$4,'{"line":5}','Estimate 1850 EUR','direct_text'),
      ($1,$3,'ev-compare','finding','amount_comparison','"match"','check','amount-comparison',null,'{}','Amounts match','amount_comparison'),
      ($2,$3,'ev-later','observation','declared_amount',null,'claim','CLM-SQL-001',null,'{}','Amount unknown','parsed_claim')`,
    [firstRun, nextRun, claim, estimate]);
  const link = (runId, finding, support) => db.query(`insert into public.evidence_links
    (run_id,finding_evidence_id,supporting_evidence_id) values ($1,$2,$3)`, [runId, finding, support]);
  await link(firstRun, 'ev-compare', 'ev-declared');
  await link(firstRun, 'ev-compare', 'ev-estimate');
  await denied(() => link(firstRun, 'ev-compare', 'ev-later'), '23503');
  await denied(() => link(firstRun, 'ev-compare', 'ev-declared'), '23505');
  await denied(() => link(firstRun, 'ev-compare', 'ev-compare'), '23514');
  await denied(() => db.query("update public.evidence set summary = 'revised' where run_id = $1", [firstRun]), '42501');
  const extractionRun = {
    schema_version: '1.0', run_id: 'ba259a82-de89-4f55-bd41-b510690d4598', claim_uuid: claim,
    claim_id: 'CLM-SQL-001', created_at: '2026-12-11T12:00:00Z', issues: [], evidence_links: [],
    evidence: [{
      evidence_id: 'ev-extracted-total', kind: 'observation', field: 'repair_estimate_total',
      value: { amount: 1850, currency: 'EUR' }, source_type: 'document', source_ref: 'estimate.txt',
      attachment_id: estimate, location: { line: 5 }, original_text: 'Total TTC: 1850 EUR',
      summary: 'Repair estimate total', method: 'direct_text', model_version: null, confidence: null,
    }],
  };
  const publishRun = (report) => db.query('select public.publish_evidence_run($1,$2::jsonb) as id', [claim, JSON.stringify(report)]);
  const published = (await publishRun(extractionRun)).rows[0].id;
  assert.equal(published, extractionRun.run_id);
  assert.equal((await publishRun(extractionRun)).rows[0].id, published);
  const outcome = JSON.parse(JSON.stringify(extractionRun));
  outcome.evidence[0].value.amount = 1;
  await denied(() => publishRun(outcome), '23505');
  outcome.run_id = '4af738ce-98cb-4380-83ad-74e77a967913';
  outcome.evidence[0].kind = 'finding';
  await denied(() => publishRun(outcome), '23514');
  outcome.evidence[0].kind = 'observation';
  outcome.evidence[0].attachment_id = extra;
  await denied(() => publishRun(outcome), '23503');
  assert.equal(await count('select count(*) from public.investigation_runs'), 3);


  await asUser(owner);
  assert.equal(await count('select count(*) from public.investigations'), 1);
  assert.equal(await count('select count(*) from public.investigation_runs'), 3);
  assert.equal(await count('select count(*) from public.evidence'), 5);
  assert.equal(await count("select count(*) from public.evidence where value = '{\"amount\":1850,\"currency\":\"EUR\"}'::jsonb and source_ref = 'estimate.txt'"), 1);
  await denied(() => publishRun(extractionRun), '42501');
  assert.equal(await count('select count(*) from public.evidence_links'), 2);
  await denied(() => db.query("update public.evidence set summary = 'changed'"), '42501');
  await asUser(other);
  assert.equal(await count('select count(*) from public.investigations'), 0);
  assert.equal(await count('select count(*) from public.investigation_runs'), 0);
  assert.equal(await count('select count(*) from public.evidence'), 0);
  assert.equal(await count('select count(*) from public.evidence_links'), 0);
  const withMissing = (await db.query('select * from public.submit_claim($1)', [reserve])).rows[0];
  assert.match(withMissing.validation_warnings[0], /Repair estimate missing/);


  await asUser(owner);
  assert.equal(await count("select count(*) from public.evidence_jobs where status = 'queued'"), 1);
  await denied(() => db.query('select * from public.take_evidence_job($1)', [claim]), '42501');

  await db.exec('reset role; set role service_role;');
  const [job] = (await db.query('select * from public.take_evidence_job($1)', [claim])).rows;
  assert.equal(job.claim_id, claim);
  assert.equal((await db.query('select * from public.take_evidence_job($1)', [claim])).rows.length, 0);
  const jobRun = {
    ...extractionRun, run_id: job.run_id,
    document_routes: [{ attachment_id: estimate, readers: ['direct_text'], status: 'extracted' }],
    evidence: [
      { ...extractionRun.evidence[0], evidence_id: 'ev-quote-total', value: { amount: 2150, currency: 'EUR' } },
      { ...extractionRun.evidence[0], evidence_id: 'ev-declaration-total', attachment_id: null,
        field: 'declared_amount', original_text: null, summary: 'Declared amount 1850 EUR',
        source_type: 'claim', source_ref: 'CLM-SQL-001', method: 'parsed_claim',
        value: { amount: 1850, currency: 'EUR' }, location: { json_pointer: '/estimated_amount_eur' } },
    ],
  };
  const completeJob = (token) => db.query(
    'select public.complete_evidence_job($1,$2,$3::jsonb) as run_id', [claim, token, JSON.stringify(jobRun)]
  );
  await denied(() => completeJob(firstRun), '23514');
  assert.equal((await completeJob(job.lease_token)).rows[0].run_id, job.run_id);
  assert.equal((await completeJob(job.lease_token)).rows[0].run_id, job.run_id);
  assert.equal((await db.query('select * from public.take_evidence_job($1)', [claim])).rows.length, 0);
  const verified = await db.query(`select evidence_id, field, value, source_ref, location
    from public.evidence where run_id = $1 order by evidence_id`, [job.run_id]);
  assert.deepEqual(verified.rows.map((row) => row.value.amount), [1850,2150]);
  assert.equal(await count('select count(*) from public.investigation_runs where run_id=$1', [job.run_id]), 1);
  assert.equal(await count("select count(*) from public.evidence_jobs where status='completed' and claim_id=$1",[claim]), 1);

  await asUser(other);
  assert.equal(await count('select count(*) from public.evidence_jobs where claim_id=$1',[claim]), 0);
  const missingJob = (await db.query('select status from public.evidence_jobs where claim_id=$1', [reserve])).rows[0];
  assert.equal(missingJob.status, 'queued');
  if (process.env.VERICLAIM_SHOW_TEST_EVIDENCE === '1') {
    console.log(JSON.stringify(verified.rows, null, 2));
  }

  // Decisions. Reproduce the shared project's failure first: a security invoker
  // complete_evidence_job cannot lock the job row for service_role.
  await db.exec('reset role; alter function public.complete_evidence_job(uuid, uuid, jsonb) security invoker;');
  await db.exec('reset role; set role service_role;');
  const [reserveJob] = (await db.query('select * from public.take_evidence_job($1)', [reserve])).rows;
  const observed = (id, field, value, pointer) => ({
    evidence_id: id, kind: 'observation', field, value, source_type: 'claim', source_ref: 'CLM-SQL-001',
    attachment_id: null, location: { json_pointer: pointer }, original_text: null, summary: field,
    method: 'parsed_claim', model_version: null, confidence: null,
  });
  const decisionRun = {
    schema_version: '1.0', run_id: reserveJob.run_id, claim_uuid: reserve, claim_id: 'CLM-SQL-001',
    created_at: '2026-12-12T09:00:00Z', issues: [], evidence_links: [], document_routes: [],
    evidence: [
      observed('ev-claim-declared-amount', 'declared_amount', { amount: 1850, currency: 'EUR' }, '/estimated_amount_eur'),
      observed('ev-claim-incident-date', 'incident_date', '2026-11-17', '/incident/date'),
    ],
  };
  await denied(() => db.query('select public.complete_evidence_job($1,$2,$3::jsonb)',
    [reserve, reserveJob.lease_token, JSON.stringify(decisionRun)]), '42501');
  await db.query('select public.fail_evidence_job($1,$2)', [reserve, reserveJob.lease_token]);
  await db.exec('reset role;');
  await db.query(`update public.evidence_jobs set status='failed', attempts=3 where claim_id=$1`, [reserve]);
  await db.exec(await readFile(new URL('../migrations/202612120001_vericlaim_claim_decisions.sql', import.meta.url), 'utf8'));
  assert.deepEqual((await db.query('select status, attempts from public.evidence_jobs where claim_id=$1', [reserve])).rows[0],
    { status: 'queued', attempts: 0 });

  await db.exec('set role service_role;');
  const [decisionJob] = (await db.query('select * from public.take_evidence_job($1)', [reserve])).rows;
  const finding = {
    evidence_id: 'ev-check-repair-amount', kind: 'finding', field: 'repair_amount',
    value: { declared: { amount: 1850, currency: 'EUR' }, observed: null, status: 'ambiguous' },
    source_type: 'check', source_ref: 'nova-rule-engine-v1', attachment_id: null, location: {},
    original_text: null, summary: 'Repair amount agreement: ambiguous', method: 'deterministic_rule',
    model_version: null, confidence: null,
  };
  const recommendation = {
    coverage_decision: 'undetermined', route: 'human_review', fraud_risk: 'unknown', fraud_score: null,
    citations: ['ev-claim-declared-amount'], explanations: ['Incomplete evidence requires review under C-03.'],
  };
  const decision = {
    findings: [finding],
    evidence_links: [{ finding_evidence_id: finding.evidence_id, supporting_evidence_id: 'ev-claim-declared-amount' }],
    investigation: { status: 'requires_review', steps: [{ id: 'coverage', status: 'completed' }], result: recommendation },
  };
  const withResult = (result) => ({ ...decision, investigation: { ...decision.investigation, result } });
  const completeWithDecision = (body) => db.query(
    'select public.complete_evidence_job_with_decision($1,$2,$3::jsonb,$4::jsonb) as run_id',
    [reserve, decisionJob.lease_token, JSON.stringify(decisionRun), JSON.stringify(body)],
  );
  // An invalid decision rolls back the extraction too, and the lease stays usable.
  await denied(() => completeWithDecision(withResult({ ...recommendation, route: 'auto' })), '23514');
  await denied(() => completeWithDecision({ ...decision, evidence_links: [] }), '23514');
  await denied(() => completeWithDecision(withResult({ ...recommendation, citations: ['ev-unknown'] })), '23503');
  await denied(() => completeWithDecision({ ...decision, findings: [{ ...finding, kind: 'observation' }] }), '23514');
  assert.equal(await count(`select count(*) from public.evidence_jobs where claim_id=$1 and status='processing'`, [reserve]), 1);
  assert.equal(await count('select count(*) from public.investigation_runs where claim_id=$1', [reserve]), 0);

  assert.equal((await completeWithDecision(decision)).rows[0].run_id, decisionJob.run_id);
  assert.equal((await completeWithDecision(decision)).rows[0].run_id, decisionJob.run_id);
  assert.equal(await count(`select count(*) from public.evidence where run_id=$1 and kind='finding'`, [decisionJob.run_id]), 1);
  assert.equal(await count(`select count(*) from public.evidence where run_id=$1 and kind='observation'`, [decisionJob.run_id]), 2);
  assert.equal(await count('select count(*) from public.evidence_links where run_id=$1', [decisionJob.run_id]), 1);
  // A later decision on the same run replaces the derived findings.
  const revised = {
    ...decision,
    findings: [{ ...finding, evidence_id: 'ev-check-policy-period', field: 'policy_period' }],
    evidence_links: [{ finding_evidence_id: 'ev-check-policy-period', supporting_evidence_id: 'ev-claim-incident-date' }],
  };
  await db.query('select public.record_claim_decision($1,$2,$3::jsonb)', [reserve, decisionJob.run_id, JSON.stringify(revised)]);
  assert.deepEqual((await db.query(`select evidence_id from public.evidence where run_id=$1 and kind='finding'`,
    [decisionJob.run_id])).rows, [{ evidence_id: 'ev-check-policy-period' }]);
  await denied(() => db.query('select public.record_claim_decision($1,$2,$3::jsonb)',
    [claim, decisionJob.run_id, JSON.stringify(decision)]), '23514');

  await asUser(other);
  const storedDecision = (await db.query('select status, steps, result from public.investigations where claim_id=$1', [reserve])).rows[0];
  assert.equal(storedDecision.status, 'requires_review');
  assert.deepEqual(storedDecision.result, recommendation);
  assert.equal(await count(`select count(*) from public.evidence where kind='finding'`), 1);
  assert.equal(await count('select count(*) from public.evidence_links'), 1);
  await denied(() => db.query('select public.record_claim_decision($1,$2,$3::jsonb)',
    [reserve, decisionJob.run_id, JSON.stringify(decision)]), '42501');
  await asUser(owner);
  assert.equal(await count('select count(*) from public.investigations where claim_id=$1', [reserve]), 0);

  await db.exec('reset role; set role anon;');
  await denied(() => db.query('select * from public.claims'), '42501');
  await denied(() => db.query('select * from public.policy_contracts'), '42501');
  await denied(() => db.query('select * from public.submit_claim($1)', [claim]), '42501');
  console.log('PASS: PostgreSQL migrations, catalog contract, two-owner isolation, document metadata and object checks, idempotent submission, atomic extraction publication, idempotent retries, run history and links, Submit-triggered worker queue, investigation permissions, and atomic claim decisions.');
} catch (error) {
  console.error('FAIL:', error.code ?? '', error.message, error.detail ?? '', error.where ?? '');
  process.exitCode = 1;
} finally {
  await db.close();
}
