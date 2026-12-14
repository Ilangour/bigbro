-- One owner per transcript: files are now named "<owner>/<file>.json" (data/transcripts/<owner>/).
-- Rows indexed before owners belong to the default owner (set by rag.py as bigbro.default_owner):
-- renamed rather than re-indexed, so their embeddings are kept.
ALTER TABLE segments DROP CONSTRAINT segments_file_fkey;
ALTER TABLE passages DROP CONSTRAINT passages_file_fkey;
UPDATE files SET name = current_setting('bigbro.default_owner') || '/' || name WHERE name NOT LIKE '%/%';
UPDATE segments SET file = current_setting('bigbro.default_owner') || '/' || file WHERE file NOT LIKE '%/%';
UPDATE passages SET file = current_setting('bigbro.default_owner') || '/' || file WHERE file NOT LIKE '%/%';
ALTER TABLE segments ADD FOREIGN KEY (file) REFERENCES files(name) ON DELETE CASCADE;
ALTER TABLE passages ADD FOREIGN KEY (file) REFERENCES files(name) ON DELETE CASCADE;
ALTER TABLE segments ADD COLUMN owner text GENERATED ALWAYS AS (split_part(file, '/', 1)) STORED;
ALTER TABLE passages ADD COLUMN owner text GENERATED ALWAYS AS (split_part(file, '/', 1)) STORED;
CREATE INDEX segments_owner_start_at ON segments (owner, start_at);
CREATE INDEX passages_owner_start_at ON passages (owner, start_at);
