alter table public.attachments
  drop constraint attachments_category_check,
  add constraint attachments_category_check
    check (category in ('vehicle_photo', 'repair_estimate', 'accident_declaration', 'policy_document', 'supporting_document'));

create table public.policy_contracts (
  contract_ref text primary key,
  filename text not null,
  mime_type text not null,
  content bytea not null,
  checksum text generated always as (encode(sha256(content), 'hex')) stored,
  byte_size integer generated always as (octet_length(content)) stored
);

alter table public.policy_contracts enable row level security;

revoke all on public.policy_contracts from public, anon, authenticated, service_role;
grant select on public.policy_contracts to authenticated, service_role;

create policy authenticated_contract_catalog on public.policy_contracts
  for select to authenticated using (true);

-- Keep the seeded catalog contract available in existing and fresh projects.
-- Its normalized bytes match data/synthetic-dataset/contracts/auto-policy-synthetic.md.
insert into public.policy_contracts (contract_ref, filename, mime_type, content)
values (
  'data/synthetic-dataset/contracts/auto-policy-synthetic.md',
  'auto-policy-synthetic.md',
  'text/markdown',
  convert_to(replace($contract$# Synthetic Auto Policy

## Clause C-01 - Collision damage

Collision damage is covered when the incident occurs between the policy effective dates and the reported damage is consistent with the declared event.

## Clause C-02 - Mechanical failure

Mechanical failure without an insured collision is excluded from `collision_damage` coverage.

## Clause C-03 - Evidence requirement

The claimant must provide a description of the incident and reasonable evidence of the damage. Missing evidence does not prove fraud; it requires human review.

## Clause C-04 - Fraud review

Material contradictions between the declared date, the damage description, the repair estimate and available history require a fraud review. A fraud signal is not, by itself, proof of fraud.

## Clause C-05 - Deductible

When a covered claim is accepted, the deductible stated in the policy is subtracted from the eligible repair amount.$contract$, E'\r\n', E'\n'), 'UTF8')
);
