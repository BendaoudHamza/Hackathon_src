-- Store the decision engine's recommendation with the extraction run it is based on.
--
-- 1. Restore complete_evidence_job as SECURITY DEFINER. It locks the job row FOR UPDATE, and
--    service_role deliberately has no UPDATE grant on evidence_jobs; as a security invoker function
--    it fails with "permission denied for table evidence_jobs".
-- 2. record_claim_decision adds the deterministic findings and their citations to a completed
--    run, and sets the investigation status and result that the workspace reads.
-- 3. complete_evidence_job_with_decision commits the extraction and its decision in one transaction.
-- 4. Jobs that already failed are queued again.

create or replace function public.complete_evidence_job(p_claim_id uuid, p_lease_token uuid, p_run jsonb)
returns uuid
language plpgsql
security definer
set search_path = ''
as $$
declare
  job public.evidence_jobs;
begin
  select j.* into job from public.evidence_jobs j where j.claim_id = p_claim_id for update;
  if job.claim_id is null or job.run_id is distinct from (p_run ->> 'run_id')::uuid
     or (job.status <> 'completed' and
         (job.status <> 'processing' or job.lease_token is distinct from p_lease_token)) then
    raise exception 'The extraction lease is no longer valid.' using errcode = '23514';
  end if;
  if jsonb_typeof(p_run -> 'document_routes') is distinct from 'array'
     or jsonb_array_length(p_run -> 'document_routes') > 20 then
    raise exception 'Invalid document routing report.' using errcode = '23514';
  end if;
  perform public.publish_evidence_run(p_claim_id, p_run);
  if job.status <> 'completed' then
    update public.evidence_jobs j set status = 'completed', lease_token = null, lease_until = null,
        last_error = null, document_routes = p_run -> 'document_routes', updated_at = now()
      where j.claim_id = p_claim_id;
  end if;
  return job.run_id;
end;
$$;

create function public.record_claim_decision(p_claim_id uuid, p_run_id uuid, p_decision jsonb)
returns uuid
language plpgsql
security definer
set search_path = ''
as $$
declare
  findings jsonb := p_decision -> 'findings';
  links jsonb := p_decision -> 'evidence_links';
  outcome jsonb := p_decision -> 'investigation';
  result jsonb;
begin
  perform 1 from public.evidence_jobs j
    where j.claim_id = p_claim_id and j.run_id = p_run_id and j.status = 'completed'
    for update;
  if not found then
    raise exception 'A decision needs the claim''s completed extraction run.' using errcode = '23514';
  end if;

  if jsonb_typeof(p_decision) is distinct from 'object'
     or jsonb_typeof(findings) is distinct from 'array'
     or jsonb_typeof(links) is distinct from 'array'
     or jsonb_typeof(outcome) is distinct from 'object'
     or jsonb_typeof(outcome -> 'steps') is distinct from 'array'
     or coalesce(outcome ->> 'status', '') not in ('completed', 'failed', 'requires_review') then
    raise exception 'Invalid claim decision.' using errcode = '23514';
  end if;

  -- The workspace validates every investigation row, so reject results it cannot display.
  result := nullif(outcome -> 'result', 'null'::jsonb);
  if jsonb_array_length(findings) > 400
     or jsonb_array_length(links) > 4000
     or octet_length(p_decision::text) > 4194304
     or (result is null) <> (outcome ->> 'status' = 'failed')
     or (result is not null and (
       jsonb_typeof(result) is distinct from 'object'
       or coalesce(result ->> 'coverage_decision', '') not in ('covered', 'not_covered', 'undetermined')
       or coalesce(result ->> 'route', '') not in ('automatic', 'human_review', 'fraud_review')
       or coalesce(result ->> 'fraud_risk', '') not in ('low', 'medium', 'high', 'unknown')
       or jsonb_typeof(result -> 'citations') is distinct from 'array'))
     or exists (
       select 1 from jsonb_array_elements(findings) as entry(item)
       where jsonb_typeof(entry.item) is distinct from 'object'
          or entry.item ->> 'kind' is distinct from 'finding'
          or entry.item ->> 'source_type' is distinct from 'check'
          or entry.item ->> 'attachment_id' is not null
     ) then
    raise exception 'Invalid claim decision.' using errcode = '23514';
  end if;

  -- Findings are derived from the run's observations: a new decision replaces the previous one.
  delete from public.evidence_links l where l.run_id = p_run_id;
  delete from public.evidence e where e.run_id = p_run_id and e.kind = 'finding';

  insert into public.evidence (run_id, claim_id, evidence_id, kind, field, value, source_type, source_ref,
      attachment_id, location, original_text, summary, method, model_version, confidence)
    select p_run_id, p_claim_id, item.evidence_id, 'finding', item.field, item.value, 'check', item.source_ref,
      null, coalesce(item.location, '{}'::jsonb), item.original_text, item.summary, item.method,
      item.model_version, item.confidence
    from jsonb_to_recordset(findings) as item(evidence_id text, field text, value jsonb, source_ref text,
      location jsonb, original_text text, summary text, method text, model_version text, confidence numeric);

  -- Foreign keys ensure each link joins a finding to an observation of this run.
  insert into public.evidence_links (run_id, finding_evidence_id, supporting_evidence_id)
    select p_run_id, link.finding_evidence_id, link.supporting_evidence_id
    from jsonb_to_recordset(links) as link(finding_evidence_id text, supporting_evidence_id text);

  if exists (
    select 1 from public.evidence e
    where e.run_id = p_run_id and e.kind = 'finding' and not exists (
      select 1 from public.evidence_links l where l.run_id = p_run_id and l.finding_evidence_id = e.evidence_id
    )
  ) then
    raise exception 'Every finding must cite at least one observation.' using errcode = '23514';
  end if;

  if result is not null and exists (
    select 1 from jsonb_array_elements_text(result -> 'citations') as cited(evidence_id)
    where not exists (
      select 1 from public.evidence e where e.run_id = p_run_id and e.evidence_id = cited.evidence_id
    )
  ) then
    raise exception 'A citation does not reference stored evidence.' using errcode = '23503';
  end if;

  insert into public.investigations (claim_id, status, steps, result)
    values (p_claim_id, outcome ->> 'status', outcome -> 'steps', result)
    on conflict (claim_id) do update
      set status = excluded.status, steps = excluded.steps, result = excluded.result;
  return p_run_id;
end;
$$;

create function public.complete_evidence_job_with_decision(
  p_claim_id uuid, p_lease_token uuid, p_run jsonb, p_decision jsonb
)
returns uuid
language plpgsql
security definer
set search_path = ''
as $$
declare
  run_uuid uuid;
begin
  run_uuid := public.complete_evidence_job(p_claim_id, p_lease_token, p_run);
  perform public.record_claim_decision(p_claim_id, run_uuid, p_decision);
  return run_uuid;
end;
$$;

revoke all on function public.complete_evidence_job(uuid, uuid, jsonb),
  public.record_claim_decision(uuid, uuid, jsonb),
  public.complete_evidence_job_with_decision(uuid, uuid, jsonb, jsonb)
  from public, anon, authenticated;
grant execute on function public.complete_evidence_job(uuid, uuid, jsonb),
  public.record_claim_decision(uuid, uuid, jsonb),
  public.complete_evidence_job_with_decision(uuid, uuid, jsonb, jsonb)
  to service_role;

-- Give jobs that failed before this fix three new attempts.
update public.evidence_jobs
  set status = 'queued', attempts = 0, available_at = now(), lease_token = null, lease_until = null,
      last_error = null, updated_at = now()
  where status = 'failed';

-- Make the new functions visible to the Data API immediately.
notify pgrst, 'reload schema';
