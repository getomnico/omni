import { z } from 'zod'

/** The OAuth app that an admin adds by hand, so that people can sign in. */
export const oauthAppStatusSchema = z.discriminatedUnion('state', [
    z.object({ state: z.literal('ready'), settingsHref: z.string() }),
    z.object({
        state: z.literal('missing'),
        /** The app's name in the OAuth apps list, such as "Google Workspace". */
        displayName: z.string(),
        /** The page where an admin adds the app. */
        settingsHref: z.string(),
    }),
    z.object({ state: z.literal('check_failed') }),
])

export type OAuthAppStatus = z.infer<typeof oauthAppStatusSchema>
