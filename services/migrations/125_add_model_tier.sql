ALTER TABLE models
    ADD COLUMN tier TEXT
    CHECK (tier IN ('fast', 'balanced', 'frontier'));

COMMENT ON COLUMN models.tier IS
    'User-specified tier for a custom model, used only when services/ai/routing/model_tiers.yaml (shipped in the AI service image) does not rate it. Tiers from that file are not stored.';
