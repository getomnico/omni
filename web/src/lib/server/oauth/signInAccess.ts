import { z } from 'zod'

/** What a user allowed when they signed in to an app. Some apps use the same scopes for both. */
export type SignInAccess = 'read' | 'write'

// Older sign-ins have no access saved.
const signInConfigSchema = z.object({
    access: z.enum(['read', 'write']).optional(),
    granted_scopes: z.array(z.string()).optional(),
})

export interface SignInConfig extends Record<string, unknown> {
    access: SignInAccess
    granted_scopes: string[]
}

export function signedInToReadOnly(config: unknown): boolean {
    return signInConfigSchema.safeParse(config).data?.access === 'read'
}

/** Whether a sign-in to read only would take write access away from this earlier sign-in. */
export function losesWriteAccess(earlierConfig: unknown, readScopes: string[]): boolean {
    const earlier = signInConfigSchema.safeParse(earlierConfig).data
    if (!earlier) return false
    if (earlier.access) return earlier.access === 'write'
    return (earlier.granted_scopes ?? []).some((scope) => !readScopes.includes(scope))
}
