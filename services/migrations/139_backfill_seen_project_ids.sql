-- Chats that may have read a project before this was tracked. Which one isn't known, so
-- all of the user's projects count. Apart from 138, whose table lock would otherwise be
-- held while this reads the messages.
UPDATE chats c
SET seen_project_ids = ARRAY(SELECT p.id::text FROM projects p WHERE p.user_id = c.user_id)
WHERE EXISTS (SELECT 1 FROM projects p WHERE p.user_id = c.user_id)
  AND (
      EXISTS (
          SELECT 1 FROM chat_messages m
          WHERE m.chat_id = c.id
            AND jsonb_path_exists(
                m.message,
                '$.content[*] ? (@.type == "tool_use" && (
                    @.name == "search_chats" || @.name == "read_chat"
                    || @.name == "list_chats" || @.name == "delegate"
                    || (@.name == "search_memory" && exists(@.input.project))
                ))'
            )
      )
      -- Chats that were in another project when they saved to its memory.
      OR EXISTS (
          SELECT 1 FROM memories e
          WHERE e.source_chat_id = c.id AND e.project_id IS NOT NULL
            AND e.project_id IS DISTINCT FROM c.project_id::varchar
      )
  );
