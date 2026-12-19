-- Migration 0014: contact sheets (Phase 2). One row per built sheet; files live in dest_dir.

CREATE TABLE contact_sheets (
    id          TEXT PRIMARY KEY,
    project_id  TEXT NOT NULL REFERENCES projects(id),
    batch_id    TEXT REFERENCES batches(id),
    title       TEXT NOT NULL,
    dest_dir    TEXT NOT NULL,
    pdf_path    TEXT NOT NULL,
    html_path   TEXT NOT NULL,
    count       INTEGER NOT NULL,
    page_count  INTEGER NOT NULL,
    created_at  TEXT NOT NULL
);
CREATE INDEX contact_sheets_project ON contact_sheets(project_id, created_at);
