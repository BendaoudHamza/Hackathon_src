alter table public.investigation_runs
  add column payload_sha256 text check (payload_sha256 ~ '^[0-9a-f]{64}$');

create function public.publish_evidence_run(p_claim_id uuid, p_run jsonb)
returns uuid
language plpgsql
security invoker
set search_path = ''
as $$
declare
  claim_reference text;
  run_uuid uuid;
  digest text;
  new_run uuid;
begin
  select c.claim_id into claim_reference from public.claims c
  where c.id = p_claim_id and c.status = 'submitted';
  if claim_reference is null then
    raise exception 'A submitted claim is required.' using errcode = '23514';
  end if;

  if p_run ->> 'schema_version' is distinct from '1.0'
     or (p_run ->> 'claim_uuid')::uuid is distinct from p_claim_id
     or p_run ->> 'claim_id' is distinct from claim_reference
     or jsonb_typeof(p_run -> 'issues') is distinct from 'array'
     or jsonb_typeof(p_run -> 'evidence') is distinct from 'array'
     or p_run -> 'evidence_links' is distinct from '[]'::jsonb then
    raise exception 'Invalid extraction-only evidence run.' using errcode = '23514';
  end if;

  if jsonb_array_length(p_run -> 'evidence') not between 1 and 400
     or jsonb_array_length(p_run -> 'issues') > 400
     or octet_length(p_run::text) > 1048576
     or exists (
       select 1 from jsonb_array_elements(p_run -> 'evidence') as entry(item)
       where jsonb_typeof(entry.item) is distinct from 'object'
          or entry.item ->> 'kind' is distinct from 'observation'
          or entry.item -> 'value' is null
          or entry.item -> 'value' = 'null'::jsonb
     ) then
    raise exception 'Extraction runs require verified observations only.' using errcode = '23514';
  end if;

  run_uuid := (p_run ->> 'run_id')::uuid;
  digest := encode(sha256(convert_to(p_run::text, 'UTF8')), 'hex');
  insert into public.investigations (claim_id, status)
    values (p_claim_id, 'queued') on conflict (claim_id) do nothing;
  insert into public.investigation_runs (run_id, claim_id, created_at, issues, payload_sha256)
    values (run_uuid, p_claim_id, (p_run ->> 'created_at')::timestamptz, p_run -> 'issues', digest)
    on conflict (run_id) do nothing returning run_id into new_run;

  if new_run is null then
    if exists (select 1 from public.investigation_runs r where r.run_id = run_uuid
               and r.claim_id = p_claim_id and r.payload_sha256 = digest) then
      return run_uuid;
    end if;
    raise exception 'This run ID already exists with different evidence.' using errcode = '23505';
  end if;

  if exists (
    select 1 from jsonb_array_elements(p_run -> 'evidence') as entry(item)
    where entry.item ->> 'attachment_id' is not null and not exists (
      select 1 from public.attachments a
      where a.id = (entry.item ->> 'attachment_id')::uuid and a.claim_id = p_claim_id
        and a.upload_status = 'uploaded' and a.checksum is not null
    )
  ) then
    raise exception 'An observation references an unavailable attachment.' using errcode = '23503';
  end if;

  insert into public.evidence (run_id, claim_id, evidence_id, kind, field, value,
    source_type, source_ref, attachment_id, location, original_text, summary, method, model_version, confidence)
    select run_uuid, p_claim_id, item.evidence_id, item.kind, item.field, item.value,
      item.source_type, item.source_ref, item.attachment_id, item.location, item.original_text,
      item.summary, item.method, item.model_version, item.confidence
    from jsonb_to_recordset(p_run -> 'evidence') as item(
      evidence_id text, kind text, field text, value jsonb, source_type text, source_ref text,
      attachment_id uuid, location jsonb, original_text text, summary text, method text,
      model_version text, confidence numeric);
  return run_uuid;
end;
$$;

revoke all on function public.publish_evidence_run(uuid, jsonb) from public, anon, authenticated;
grant execute on function public.publish_evidence_run(uuid, jsonb) to service_role;
