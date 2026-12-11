ALTER TABLE models
    ADD COLUMN routing_tier_override TEXT
    CHECK (routing_tier_override IN ('low', 'medium', 'high'));

COMMENT ON COLUMN models.routing_tier_override IS
    'Admin override only. A model''s tier normally comes from services/ai/routing/model_tiers.yaml, shipped in the AI service image, and is not stored. NULL means no override, not unrated.';
