create table public.evidence_jobs (
  claim_id uuid primary key references public.claims(id),
  run_id uuid not null unique default gen_random_uuid(),
  status text not null default 'queued' check (status in ('queued', 'processing', 'completed', 'failed')),
  attempts integer not null default 0 check (attempts between 0 and 3),
  available_at timestamptz not null default now(),
  lease_until timestamptz,
  lease_token uuid,
  last_error text,
  document_routes jsonb not null default '[]'::jsonb check (jsonb_typeof(document_routes) = 'array'),
  updated_at timestamptz not null default now(),
  check ((status = 'processing') = (lease_until is not null and lease_token is not null))
);

create index evidence_jobs_available on public.evidence_jobs (available_at, claim_id)
  where status in ('queued', 'processing');
alter table public.evidence_jobs enable row level security;

revoke all on public.evidence_jobs from public, anon, authenticated, service_role;
grant select (claim_id, run_id, status, attempts, last_error, document_routes, updated_at)
  on public.evidence_jobs to authenticated;
grant select on public.evidence_jobs to service_role;
create policy read_own_evidence_job on public.evidence_jobs for select to authenticated
  using (exists (
    select 1 from public.claims c where c.id = evidence_jobs.claim_id and c.user_id = (select auth.uid())
  ));

create function vericlaim_private.enqueue_evidence_job()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
begin
  insert into public.evidence_jobs (claim_id) values (new.id) on conflict (claim_id) do nothing;
  return new;
end;
$$;

create trigger enqueue_submitted_claim_evidence
after insert or update of status on public.claims
for each row when (new.status = 'submitted')
execute function vericlaim_private.enqueue_evidence_job();

insert into public.evidence_jobs (claim_id)
  select c.id from public.claims c
  where c.status = 'submitted' and not exists (
    select 1 from public.investigation_runs r where r.claim_id = c.id
  ) on conflict (claim_id) do nothing;

create function public.take_evidence_job(p_claim_id uuid default null)
returns table(claim_id uuid, run_id uuid, lease_token uuid)
language plpgsql
security definer
set search_path = ''
as $$
begin
  update public.evidence_jobs j set status = 'failed', lease_token = null, lease_until = null,
      last_error = 'Extraction stopped before completion.', updated_at = now()
    where j.status = 'processing' and j.attempts = 3 and j.lease_until <= now()
      and (p_claim_id is null or j.claim_id = p_claim_id);

  return query
  with candidate as (
    select j.claim_id from public.evidence_jobs j
    where j.attempts < 3
      and (p_claim_id is null or j.claim_id = p_claim_id)
      and ((j.status = 'queued' and j.available_at <= now()) or
           (j.status = 'processing' and j.lease_until <= now()))
    order by j.available_at, j.claim_id
    limit 1
    for update skip locked
  )
  update public.evidence_jobs j
      set status = 'processing', lease_token = gen_random_uuid(),
          lease_until = now() + interval '30 minutes', attempts = j.attempts + 1, updated_at = now()
    from candidate c where j.claim_id = c.claim_id
    returning j.claim_id, j.run_id, j.lease_token;
end;
$$;

create function public.complete_evidence_job(p_claim_id uuid, p_lease_token uuid, p_run jsonb)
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

create function public.fail_evidence_job(p_claim_id uuid, p_lease_token uuid)
returns boolean
language sql
security definer
set search_path = ''
as $$
  with failure as (
    update public.evidence_jobs j set status = case when j.attempts >= 3 then 'failed' else 'queued' end,
      lease_token = null, lease_until = null, available_at = now() + interval '10 seconds' * j.attempts,
      last_error = 'Extraction could not finish. The uploaded files are still available.', updated_at = now()
    where j.claim_id = p_claim_id and j.status = 'processing' and j.lease_token = p_lease_token
    returning 1
  ) select exists (select 1 from failure)
$$;

revoke all on function public.take_evidence_job(uuid),
  public.complete_evidence_job(uuid, uuid, jsonb), public.fail_evidence_job(uuid, uuid)
  from public, anon, authenticated;
grant execute on function public.take_evidence_job(uuid),
  public.complete_evidence_job(uuid, uuid, jsonb), public.fail_evidence_job(uuid, uuid)
  to service_role;
