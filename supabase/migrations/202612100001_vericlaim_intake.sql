create schema if not exists vericlaim_private;
revoke all on schema vericlaim_private from public;

create table public.profiles (
  id uuid primary key references auth.users(id) on delete cascade,
  display_name text check (char_length(display_name) <= 160),
  role text not null default 'investigator'
    check (role in ('investigator', 'senior_reviewer', 'administrator')),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create table public.policies (
  policy_id text primary key check (char_length(policy_id) between 1 and 128),
  product text not null,
  effective_from date,
  effective_to date,
  coverage text[] not null,
  deductible_eur numeric(14, 2) not null check (deductible_eur between 0 and 999999999999.99),
  contract_ref text,
  check (effective_from is null or effective_to is null or effective_from <= effective_to)
);

create table public.claims (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null default auth.uid() references auth.users(id),
  claim_id text not null check (char_length(btrim(claim_id)) between 1 and 128),
  domain text not null default 'auto' check (domain = 'auto'),
  policy_id text references public.policies(policy_id),
  requested_policy_id text check (char_length(requested_policy_id) <= 128),
  declared_at timestamptz,
  incident_date date,
  incident_location text check (char_length(incident_location) <= 300),
  incident_type text check (char_length(incident_type) <= 80),
  incident_description text check (char_length(incident_description) <= 6000),
  estimated_amount_eur numeric(14, 2) check (estimated_amount_eur between 0 and 999999999999.99),
  currency text not null default 'EUR' check (currency = 'EUR'),
  reported_by text check (char_length(reported_by) <= 128),
  status text not null default 'draft' check (status in ('draft', 'submitted')),
  validation_warnings jsonb not null default '[]' check (jsonb_typeof(validation_warnings) = 'array'),
  original_payload jsonb,
  draft_fields jsonb check (draft_fields is null or jsonb_typeof(draft_fields) = 'object'),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  submitted_at timestamptz,
  unique (user_id, claim_id),
  check (status = 'draft' or (
    submitted_at is not null
    and declared_at is not null
    and incident_date is not null
    and incident_date <= (declared_at at time zone 'UTC')::date
    and policy_id is not null
    and (requested_policy_id is null or requested_policy_id = policy_id)
    and nullif(btrim(incident_type), '') is not null
    and nullif(btrim(incident_description), '') is not null
    and estimated_amount_eur is not null
    and nullif(btrim(reported_by), '') is not null
  ))
);

create index claims_by_owner_and_update on public.claims (user_id, updated_at desc);

create table public.attachments (
  id uuid primary key default gen_random_uuid(),
  claim_id uuid not null references public.claims(id),
  original_filename text not null check (char_length(original_filename) between 1 and 255),
  storage_bucket text not null default 'claim-attachments' check (storage_bucket = 'claim-attachments'),
  storage_path text not null unique,
  file_extension text not null check (file_extension in ('jpg', 'jpeg', 'png', 'webp', 'svg', 'pdf', 'txt', 'json')),
  declared_mime_type text not null default '' check (char_length(declared_mime_type) <= 150),
  detected_mime_type text not null,
  category text not null check (category in ('vehicle_photo', 'repair_estimate', 'accident_declaration', 'supporting_document')),
  file_size bigint not null check (file_size between 1 and 20971520),
  checksum text check (checksum ~ '^[a-f0-9]{64}$'),
  upload_status text not null default 'pending' check (upload_status in ('pending', 'uploaded', 'failed', 'deleting')),
  original_reference text check (char_length(original_reference) <= 1024),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  check (detected_mime_type = case file_extension
    when 'jpg' then 'image/jpeg'
    when 'jpeg' then 'image/jpeg'
    when 'png' then 'image/png'
    when 'webp' then 'image/webp'
    when 'svg' then 'image/svg+xml'
    when 'pdf' then 'application/pdf'
    when 'txt' then 'text/plain'
    when 'json' then 'application/json'
  end)
);

create index attachments_by_claim on public.attachments (claim_id, created_at);
create unique index attachment_checksum_per_claim on public.attachments (claim_id, checksum)
  where checksum is not null;

create table public.investigations (
  claim_id uuid primary key references public.claims(id),
  status text not null check (status in ('queued', 'processing', 'completed', 'failed', 'requires_review')),
  steps jsonb not null default '[]' check (jsonb_typeof(steps) = 'array'),
  result jsonb check (result is null or jsonb_typeof(result) = 'object'),
  updated_at timestamptz not null default now()
);

alter table public.profiles enable row level security;
alter table public.policies enable row level security;
alter table public.claims enable row level security;
alter table public.attachments enable row level security;
alter table public.investigations enable row level security;

revoke all on public.profiles, public.policies, public.claims, public.attachments, public.investigations from public, anon, authenticated;
grant select on public.profiles, public.policies, public.claims, public.attachments, public.investigations to authenticated;
grant update (display_name) on public.profiles to authenticated;
grant insert, update on public.claims to authenticated;
grant insert, update, delete on public.attachments to authenticated;
grant select on public.policies, public.claims, public.attachments to service_role;
grant select, insert, update on public.investigations to service_role;

create policy own_profile_select on public.profiles for select to authenticated
  using (id = (select auth.uid()));
create policy own_profile_update on public.profiles for update to authenticated
  using (id = (select auth.uid())) with check (id = (select auth.uid()));
create policy authenticated_policy_catalog on public.policies for select to authenticated using (true);

create policy own_claims_select on public.claims for select to authenticated
  using (user_id = (select auth.uid()));
create policy own_draft_insert on public.claims for insert to authenticated
  with check (user_id = (select auth.uid()) and status = 'draft' and submitted_at is null);
create policy own_draft_update on public.claims for update to authenticated
  using (user_id = (select auth.uid()) and status = 'draft')
  with check (user_id = (select auth.uid()) and status = 'draft' and submitted_at is null);

create policy own_attachments_select on public.attachments for select to authenticated
  using (exists (select 1 from public.claims as c where c.id = attachments.claim_id and c.user_id = (select auth.uid())));
create policy own_draft_attachments_insert on public.attachments for insert to authenticated
  with check (exists (select 1 from public.claims as c where c.id = attachments.claim_id and c.user_id = (select auth.uid()) and c.status = 'draft'));
create policy own_draft_attachments_update on public.attachments for update to authenticated
  using (exists (select 1 from public.claims as c where c.id = attachments.claim_id and c.user_id = (select auth.uid()) and c.status = 'draft'))
  with check (exists (select 1 from public.claims as c where c.id = attachments.claim_id and c.user_id = (select auth.uid()) and c.status = 'draft'));
create policy own_draft_attachments_delete on public.attachments for delete to authenticated
  using (exists (select 1 from public.claims as c where c.id = attachments.claim_id and c.user_id = (select auth.uid()) and c.status = 'draft'));
create policy own_investigations_select on public.investigations for select to authenticated
  using (exists (select 1 from public.claims as c where c.id = investigations.claim_id and c.user_id = (select auth.uid())));

create function vericlaim_private.set_updated_at() returns trigger
language plpgsql set search_path = '' as $$
begin
  new.updated_at := now();
  return new;
end;
$$;

create trigger update_profile_timestamp before update on public.profiles
  for each row execute function vericlaim_private.set_updated_at();
create trigger update_claim_timestamp before update on public.claims
  for each row execute function vericlaim_private.set_updated_at();
create trigger update_attachment_timestamp before update on public.attachments
  for each row execute function vericlaim_private.set_updated_at();
create trigger update_investigation_timestamp before update on public.investigations
  for each row execute function vericlaim_private.set_updated_at();

do $$
begin
  if exists (select 1 from pg_catalog.pg_publication where pubname = 'supabase_realtime' and not puballtables)
     and not exists (select 1 from pg_catalog.pg_publication_tables
       where pubname = 'supabase_realtime' and schemaname = 'public' and tablename = 'investigations') then
    alter publication supabase_realtime add table public.investigations;
  end if;
end;
$$;

create function vericlaim_private.create_profile() returns trigger
language plpgsql security definer set search_path = '' as $$
begin
  insert into public.profiles (id, display_name)
  values (new.id, left(nullif(btrim(new.raw_user_meta_data ->> 'display_name'), ''), 160))
  on conflict (id) do nothing;
  return new;
end;
$$;

create trigger vericlaim_profile_on_signup after insert on auth.users
  for each row execute function vericlaim_private.create_profile();
insert into public.profiles (id, display_name)
select id, left(nullif(btrim(raw_user_meta_data ->> 'display_name'), ''), 160) from auth.users
on conflict (id) do nothing;

insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values ('claim-attachments', 'claim-attachments', false, 20971520, array[
  'image/jpeg', 'image/png', 'image/webp', 'image/svg+xml', 'application/pdf', 'text/plain', 'application/json'
]);

create function vericlaim_private.attachment_is_stored(
  p_bucket text, p_path text, p_size bigint, p_mime text
) returns boolean
language sql stable set search_path = '' as $$
  select exists (
    select 1 from storage.objects as o
    where o.bucket_id = p_bucket and o.name = p_path
      and o.metadata ->> 'size' = p_size::text
      and lower(btrim(split_part(o.metadata ->> 'mimetype', ';', 1))) = p_mime
  )
$$;

-- Serialize attachment mutations with submission on the same claim row.
create function vericlaim_private.guard_attachment() returns trigger
language plpgsql security definer set search_path = '' as $$
declare
  owner_id uuid;
  parent_status text;
  parent_id uuid;
begin
  parent_id := case when tg_op = 'DELETE' then old.claim_id else new.claim_id end;
  select c.user_id, c.status into owner_id, parent_status
  from public.claims as c where c.id = parent_id for update;

  if parent_status is distinct from 'draft' then
    raise exception 'Attachments can be changed only on an existing draft.' using errcode = '23514';
  end if;

  if tg_op = 'DELETE' then
    if old.upload_status <> 'deleting' or exists (
      select 1 from storage.objects as o where o.bucket_id = old.storage_bucket and o.name = old.storage_path
    ) then
      raise exception 'Mark the attachment for removal and delete its storage object first.' using errcode = '23514';
    end if;
    return old;
  end if;

  if tg_op = 'INSERT' then
    if new.upload_status <> 'pending' or new.storage_path <> (
      owner_id::text || '/' || new.claim_id::text || '/' || new.category || '/' || new.id::text || '.' || new.file_extension
    ) then
      raise exception 'An attachment must start pending at its claim-owned storage path.' using errcode = '23514';
    end if;
    if (select count(*) from public.attachments as a where a.claim_id = parent_id) >= 20 then
      raise exception 'A claim can contain at most 20 attachments.' using errcode = '23514';
    end if;
  else
    if row(new.id, new.claim_id, new.storage_bucket, new.storage_path, new.file_extension,
           new.detected_mime_type, new.file_size, new.checksum)
      is distinct from row(old.id, old.claim_id, old.storage_bucket, old.storage_path, old.file_extension,
                           old.detected_mime_type, old.file_size, old.checksum) then
      raise exception 'Attachment identity and stored object metadata are immutable.' using errcode = '23514';
    end if;
    if (old.upload_status = 'deleting' and new.upload_status <> 'deleting') or
       (old.upload_status = 'uploaded' and new.upload_status not in ('uploaded', 'deleting')) then
      raise exception 'Invalid attachment status transition.' using errcode = '23514';
    end if;
  end if;

  if new.upload_status = 'uploaded' and not vericlaim_private.attachment_is_stored(
    new.storage_bucket, new.storage_path, new.file_size, new.detected_mime_type
  ) then
    raise exception 'The stored attachment is missing or its size or format differs from the reservation.' using errcode = '23514';
  end if;

  return new;
end;
$$;

create trigger guard_attachment_mutation before insert or update or delete on public.attachments
  for each row execute function vericlaim_private.guard_attachment();

-- Each private object is linked to metadata on a claim visible to the caller.
create policy claim_attachment_object_select on storage.objects for select to authenticated
  using (bucket_id = 'claim-attachments' and exists (
    select 1 from public.attachments as a join public.claims as c on c.id = a.claim_id
    where a.storage_path = storage.objects.name and a.storage_bucket = storage.objects.bucket_id
      and c.user_id = (select auth.uid())
  ));

create policy claim_attachment_object_insert on storage.objects for insert to authenticated
  with check (bucket_id = 'claim-attachments' and exists (
    select 1 from public.attachments as a join public.claims as c on c.id = a.claim_id
    where a.storage_path = storage.objects.name and a.storage_bucket = storage.objects.bucket_id
      and c.user_id = (select auth.uid()) and c.status = 'draft' and a.upload_status = 'pending'
  ));

create policy claim_attachment_object_delete on storage.objects for delete to authenticated
  using (bucket_id = 'claim-attachments' and exists (
    select 1 from public.attachments as a join public.claims as c on c.id = a.claim_id
    where a.storage_path = storage.objects.name and a.storage_bucket = storage.objects.bucket_id
      and c.user_id = (select auth.uid()) and c.status = 'draft' and a.upload_status = 'deleting'
  ));

create function public.submit_claim(p_claim_id uuid, p_expected_updated_at timestamptz default null) returns setof public.claims
language plpgsql security definer set search_path = '' as $$
declare
  result public.claims;
  warnings jsonb;
  missing_estimate constant text := 'Repair estimate missing. This claim may require additional review.';
begin
  select c.* into result from public.claims as c
  where c.id = p_claim_id and c.user_id = auth.uid() for update;
  if not found then
    raise exception 'Claim unavailable.' using errcode = '42501';
  end if;

  -- Return the existing submission when a client retries after a lost response.
  if result.status = 'submitted' then
    return next result;
    return;
  end if;

  if p_expected_updated_at is not null and result.updated_at <> p_expected_updated_at then
    raise exception 'This draft was changed elsewhere. Reopen it before submitting.' using errcode = '40001';
  end if;

  if exists (
    select 1 from public.attachments as a
    where a.claim_id = p_claim_id and (a.upload_status <> 'uploaded' or not vericlaim_private.attachment_is_stored(
      a.storage_bucket, a.storage_path, a.file_size, a.detected_mime_type
    ))
  ) then
    raise exception 'Resolve incomplete attachment uploads before submitting.' using errcode = '23514';
  end if;

  if exists (
    select a.original_reference from public.attachments as a
    where a.claim_id = p_claim_id and a.original_reference is not null
    group by a.original_reference having count(*) > 1
  ) then
    raise exception 'Match each imported attachment reference to only one file.' using errcode = '23514';
  end if;

  warnings := result.validation_warnings - missing_estimate;
  if not exists (
    select 1 from public.attachments as a where a.claim_id = p_claim_id and a.category = 'repair_estimate'
  ) then
    warnings := warnings || jsonb_build_array(missing_estimate);
  end if;

  update public.claims as c
  set status = 'submitted', declared_at = now(), submitted_at = now(), validation_warnings = warnings
  where c.id = p_claim_id
  returning c.* into result;
  return next result;
end;
$$;

revoke all on function public.submit_claim(uuid, timestamptz) from public, anon, authenticated;
grant execute on function public.submit_claim(uuid, timestamptz) to authenticated;
