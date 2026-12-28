-- Accurova Platinum — Supabase schema for Phase 4 cloud sync.
-- Run once in the Supabase SQL editor. The Platinum app talks to PostgREST with a
-- least-privilege key/role; never put the service-role key in the desktop app or browser.
-- Local SQLite remains authoritative and works offline; this schema stores synced metadata
-- (recipes, ratings, batches, statuses, projects/clients) and every version for history.

create schema if not exists accurova_platinum;

create table if not exists accurova_platinum.sync_devices (
    id            text primary key,
    name          text not null,
    last_sync_at  timestamptz,
    created_at    timestamptz not null default now(),
    updated_at    timestamptz not null default now()
);

create table if not exists accurova_platinum.sync_records (
    table_name  text not null,
    record_id   text not null,
    project_id  text,
    data        jsonb not null,
    updated_at  timestamptz not null default now(),
    version     integer not null default 1,
    device_id   text,
    primary key (table_name, record_id)
);
create index if not exists sync_records_project on accurova_platinum.sync_records(project_id);
create index if not exists sync_records_updated on accurova_platinum.sync_records(updated_at);

-- Append-only version history: one row per successful push/resolution.
create table if not exists accurova_platinum.sync_versions (
    id          bigserial primary key,
    table_name  text not null,
    record_id   text not null,
    version     integer not null,
    data        jsonb not null,
    device_id   text,
    created_at  timestamptz not null default now()
);
create index if not exists sync_versions_record on accurova_platinum.sync_versions(table_name, record_id, version desc);

alter table accurova_platinum.sync_devices enable row level security;
alter table accurova_platinum.sync_records enable row level security;
alter table accurova_platinum.sync_versions enable row level security;

-- Least-privilege runtime role (create a login/API key for this role in Supabase if needed).
do $$
begin
  if not exists (select 1 from pg_roles where rolname = 'accurova_platinum_app') then
    create role accurova_platinum_app nologin;
  end if;
end
$$;

revoke all on schema accurova_platinum from public;
revoke all on all tables in schema accurova_platinum from anon, authenticated;
grant usage on schema accurova_platinum to accurova_platinum_app;
grant select, insert, update on accurova_platinum.sync_devices, accurova_platinum.sync_records to accurova_platinum_app;
grant select, insert on accurova_platinum.sync_versions to accurova_platinum_app;
grant usage, select on all sequences in schema accurova_platinum to accurova_platinum_app;

-- Notes:
-- * Platinum reads/writes through PostgREST headers Accept-Profile/Content-Profile: accurova_platinum.
-- * Deletions are not propagated yet (no tombstones); records are additive/updatable.
-- * Client favourites/comments/selection state for galleries lives in the gallery Worker schema
--   (apps/gallery/supabase/schema.sql) and is intentionally separate from photo metadata.
