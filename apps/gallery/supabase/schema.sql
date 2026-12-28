-- Accurova Gallery — Supabase schema (Phase 2, D9).
-- Run in the Supabase SQL editor (or psql) once. The Worker talks to these tables through
-- the PostgREST endpoint with a service-role key (never exposed to the browser).
-- R2 remains the source of image bytes and a fallback store when SUPABASE_URL is not set.

create schema if not exists accurova_platinum;

create table if not exists accurova_platinum.galleries (
    id          uuid primary key,
    slug        text not null unique,
    project_id  text,
    title       text not null,
    config      jsonb not null,
    created_at  timestamptz not null default now(),
    updated_at  timestamptz not null default now()
);

create table if not exists accurova_platinum.gallery_state (
    gallery_slug  text not null references accurova_platinum.galleries(slug) on delete cascade,
    client_id     text not null,
    state         jsonb not null default '{}'::jsonb,
    updated_at    timestamptz not null default now(),
    primary key (gallery_slug, client_id)
);

-- Least-privilege runtime role: the Worker uses the service key, so no anon/authenticated
-- policies are granted. Keep the schema out of the public API surface.
alter table accurova_platinum.galleries enable row level security;
alter table accurova_platinum.gallery_state enable row level security;
revoke all on schema accurova_platinum from anon, authenticated;
revoke all on all tables in schema accurova_platinum from anon, authenticated;

-- Example upsert used by tools/publish_gallery.py:
-- insert into accurova_platinum.galleries (id, slug, project_id, title, config)
-- values ('<uuid>', '<slug>', '<project>', '<title>', '<config json>')
-- on conflict (slug) do update set config = excluded.config, title = excluded.title, updated_at = now();
