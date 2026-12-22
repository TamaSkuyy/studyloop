-- Text and markdown sources have no origin URL; only fetched web sources do.
ALTER TABLE sources ALTER COLUMN origin DROP NOT NULL;
