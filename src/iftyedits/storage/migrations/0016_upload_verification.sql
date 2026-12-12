-- After an upload, the studio asks YouTube for the video's own record and stores what it said
-- (visibility, upload and processing state, problems) as JSON. Additive only.
ALTER TABLE youtube_uploads ADD COLUMN verification TEXT;
