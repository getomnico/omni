// The `change_setting` tool: the model proposes a change, and this app saves it once the user
// approves the card.
import { z } from 'zod'

export const CHANGE_SETTING_TOOL_NAME = 'change_setting'

/** What the card says. It comes from the server, never from the model. */
export const settingChangeCardSchema = z
    .object({
        /** Follows "Omni wants to". */
        action: z.string(),
        from: z.string().nullable(),
        to: z.string().nullable(),
        note: z.string().nullable(),
    })
    .strict()

export type SettingChangeCard = z.infer<typeof settingChangeCardSchema>

/** Without a card, the change can't be made, and `problem` tells the user why. */
export type SettingChangePreview = { card: SettingChangeCard } | { problem: string }

/** Stored on the approval, and read back by the tool. */
export type SettingChangeOutcome = { status: 'saved' | 'failed'; message: string }
