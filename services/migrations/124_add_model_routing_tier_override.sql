ALTER TABLE models
    ADD COLUMN routing_tier_override TEXT
    CHECK (routing_tier_override IN ('low', 'medium', 'high'));
