-- The desktop folder a chat works in. The folder's path stays on the device;
-- the workspace only knows the device's id and label for it.
CREATE TABLE chat_local_folders (
    chat_id CHAR(26) PRIMARY KEY REFERENCES chats(id) ON DELETE CASCADE,
    device_id CHAR(26) NOT NULL REFERENCES devices(id) ON DELETE CASCADE,
    root_id TEXT NOT NULL,
    root_label TEXT NOT NULL,
    -- Set when the user allowed edits for the rest of the chat: the approval where they chose that.
    edits_approval_id TEXT REFERENCES tool_approvals(id) ON DELETE SET NULL,
    attached_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_chat_local_folders_device_id ON chat_local_folders(device_id);
