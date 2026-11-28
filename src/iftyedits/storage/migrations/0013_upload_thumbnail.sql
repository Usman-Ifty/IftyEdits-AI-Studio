-- What happened to the thumbnail sent after an upload.
--
-- Additive only. NULL means no thumbnail was part of the upload. A failed thumbnail never makes
-- the upload itself fail, so its outcome is kept apart from the upload's status.

ALTER TABLE youtube_uploads ADD COLUMN thumbnail_note TEXT;
