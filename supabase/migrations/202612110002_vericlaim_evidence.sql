-- One immutable set of evidence per processing run. The investigation row remains
-- the frontend's current status, and can point to a later run without replacing older evidence.
alter table public.attachments
  add constraint attachments_claim_and_id_key unique (claim_id, id);

create table public.investigation_runs (
  run_id uuid primary key default gen_random_uuid(),
  claim_id uuid not null references public.investigations(claim_id),
  created_at timestamptz not null default now(),
  issues jsonb not null default '[]'::jsonb check (jsonb_typeof(issues) = 'array'),
  unique (run_id, claim_id)
);

create index investigation_runs_claim_latest
  on public.investigation_runs (claim_id, created_at desc);

create table public.evidence (
  run_id uuid not null,
  claim_id uuid not null,
  evidence_id text not null check (evidence_id ~ '^ev-[a-z0-9-]+$'),
  kind text not null check (kind in ('observation', 'finding')),
  field text not null check (field ~ '^[a-z][a-z0-9_]*$'),
  value jsonb,
  source_type text not null check (source_type in ('claim', 'image', 'document', 'contract', 'audio', 'check')),
  source_ref text not null,
  attachment_id uuid,
  location jsonb not null default '{}'::jsonb check (jsonb_typeof(location) = 'object'),
  original_text text,
  summary text not null,
  method text not null,
  model_version text,
  confidence numeric check (confidence between 0 and 1),
  created_at timestamptz not null default now(),
  primary key (run_id, evidence_id),
  unique (run_id, evidence_id, kind),
  foreign key (run_id, claim_id) references public.investigation_runs(run_id, claim_id),
  foreign key (claim_id, attachment_id) references public.attachments(claim_id, id),
  check ((kind = 'finding') = (source_type = 'check')),
  check (source_type not in ('image', 'document', 'audio') or attachment_id is not null)
);

create table public.evidence_links (
  run_id uuid not null references public.investigation_runs(run_id),
  finding_evidence_id text not null,
  supporting_evidence_id text not null,
  finding_kind text generated always as ('finding'::text) stored,
  supporting_kind text generated always as ('observation'::text) stored,
  primary key (run_id, finding_evidence_id, supporting_evidence_id),
  foreign key (run_id, finding_evidence_id, finding_kind)
    references public.evidence(run_id, evidence_id, kind),
  foreign key (run_id, supporting_evidence_id, supporting_kind)
    references public.evidence(run_id, evidence_id, kind),
  check (finding_evidence_id <> supporting_evidence_id)
);

alter table public.investigation_runs enable row level security;
alter table public.evidence enable row level security;
alter table public.evidence_links enable row level security;

revoke all on public.investigation_runs, public.evidence, public.evidence_links
  from public, anon, authenticated, service_role;
grant select on public.investigation_runs, public.evidence, public.evidence_links to authenticated;
grant select, insert on public.investigation_runs, public.evidence, public.evidence_links to service_role;

create policy read_own_investigation_runs on public.investigation_runs for select to authenticated
  using (exists (
    select 1 from public.claims c
    where c.id = investigation_runs.claim_id and c.user_id = (select auth.uid())
  ));
create policy read_own_evidence on public.evidence for select to authenticated
  using (exists (select 1 from public.investigation_runs r where r.run_id = evidence.run_id));
create policy read_own_evidence_links on public.evidence_links for select to authenticated
  using (exists (select 1 from public.investigation_runs r where r.run_id = evidence_links.run_id));
