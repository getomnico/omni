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

export function savedScopes(config: unknown): string[] {
    return signInConfigSchema.safeParse(config).data?.granted_scopes ?? []
}

/** Whether a sign-in to read only would take write access away from this earlier sign-in. */
export function losesWriteAccess(
    earlierConfig: unknown,
    scopes: { read: string[]; write: string[] } | undefined,
): boolean {
    const earlier = signInConfigSchema.safeParse(earlierConfig).data
    if (!earlier) return false
    if (earlier.access) return earlier.access === 'write'
    if (!scopes) return false
    const writeOnly = scopes.write.filter((scope) => !scopes.read.includes(scope))
    // With the same scopes for both, an older sign-in could always write.
    if (writeOnly.length === 0) return scopes.write.length > 0
    return writeOnly.some((scope) => earlier.granted_scopes?.includes(scope))
}
