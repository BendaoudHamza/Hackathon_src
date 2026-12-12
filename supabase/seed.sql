insert into public.policies (policy_id, product, effective_from, effective_to, coverage, deductible_eur, contract_ref)
values
  ('POL-SYN-AUTO-001', 'auto-premium', '2026-01-01', '2026-12-31', array['collision_damage', 'theft', 'glass'], 300, 'data/synthetic-dataset/contracts/auto-policy-synthetic.md'),
  ('POL-SYN-AUTO-002', 'auto-premium', '2026-01-01', '2026-12-31', array['collision_damage', 'theft', 'glass'], 500, 'data/synthetic-dataset/contracts/auto-policy-synthetic.md'),
  ('POL-SYN-AUTO-003', 'auto-standard', '2026-06-01', '2026-12-31', array['collision_damage'], 750, 'data/synthetic-dataset/contracts/auto-policy-synthetic.md'),
  ('POL-SYN-AUTO-004', 'auto-basic', '2026-01-01', '2026-12-31', array['third_party_liability'], 0, 'data/synthetic-dataset/contracts/auto-policy-synthetic.md'),
  ('POL-SYN-001', 'demo-policy', null, null, array['collision_damage'], 300, 'data/synthetic-dataset/contracts/auto-policy-synthetic.md')
on conflict (policy_id) do nothing;
