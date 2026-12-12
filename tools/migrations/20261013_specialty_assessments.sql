-- Add the separate specialty / other assessment track to an existing Supabase project.
-- Safe to run more than once. RLS stays enabled with no anon/public policies.
create table if not exists public.assessment_items (
  seq bigint generated always as identity,
  key text primary key,
  data jsonb not null,
  updated_at timestamptz not null default now()
);
alter table public.assessment_items enable row level security;

grant select, insert, update, delete on public.assessment_items to service_role;

create table if not exists public.assessment_records (
  seq bigint generated always as identity,
  key text primary key,
  data jsonb not null,
  updated_at timestamptz not null default now()
);
alter table public.assessment_records enable row level security;

grant select, insert, update, delete on public.assessment_records to service_role;
grant usage, select on all sequences in schema public to service_role;
