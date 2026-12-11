-- A chat created as Auto has no model until its first stream call, when
-- omni-ai routes the first message to a model and stores it in model_id.
ALTER TABLE chats
    ADD COLUMN model_selection TEXT NOT NULL DEFAULT 'manual'
        CHECK (model_selection IN ('manual', 'auto')),
    ADD COLUMN routing_decision JSONB;

COMMENT ON COLUMN chats.routing_decision IS
    'How omni-ai chose model_id for an Auto chat. Written once, together with model_id; a set value means the chat is never routed again.';
