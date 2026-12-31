import type { Logger } from '$lib/server/logger'
import { withTimeout } from './timeout'
import type {
    FeatureLock,
    LayoutLoadContext,
    LockableSignInProvider,
    OmniServerExtension,
} from './types'

export const LAYOUT_LOAD_TIMEOUT_MS = 1000

/**
 * Runs each extension's `layoutLoad` in parallel, keyed by extension id. A
 * slow or failing extension must not break the page, so its error is logged
 * and it gets undefined.
 */
export async function loadLayoutExtensionData(
    extensions: OmniServerExtension[],
    ctx: LayoutLoadContext,
    logger: Logger,
    timeoutMs: number = LAYOUT_LOAD_TIMEOUT_MS,
): Promise<Record<string, unknown>> {
    const result: Record<string, unknown> = {}
    await Promise.all(
        extensions.map(async (ext) => {
            if (!ext.layoutLoad) return
            try {
                result[ext.id] = await withTimeout(ext.layoutLoad(ctx), timeoutMs, 'layoutLoad')
            } catch (err) {
                logger.warn('Extension layoutLoad failed', {
                    extensionId: ext.id,
                    error: err instanceof Error ? err : String(err),
                })
                result[ext.id] = undefined
            }
        }),
    )
    return result
}

const LOCKABLE: LockableSignInProvider[] = ['okta', 'entra']

/**
 * The sign-in providers extensions have locked. When two lock the same
 * provider, the first one wins. A failing extension locks nothing, unless
 * `failClosed` is set: then it locks every provider, for checks that guard a
 * change.
 */
export async function loadSignInProviderLocks(
    extensions: OmniServerExtension[],
    logger: Logger,
    { failClosed = false }: { failClosed?: boolean } = {},
): Promise<Partial<Record<LockableSignInProvider, FeatureLock>>> {
    const results = await Promise.all(
        extensions.map(async (ext) => {
            if (!ext.lockedSignInProviders) return {}
            try {
                return await ext.lockedSignInProviders()
            } catch (err) {
                logger.warn('Extension lockedSignInProviders failed', {
                    extensionId: ext.id,
                    error: err instanceof Error ? err : String(err),
                })
                if (!failClosed) return {}
                const lock: FeatureLock = {
                    reason: "Couldn't check whether this is available. Try again in a moment.",
                    action: { label: 'Reload', href: '/admin/settings/authentication' },
                }
                return Object.fromEntries(LOCKABLE.map((p) => [p, lock]))
            }
        }),
    )
    const locks: Partial<Record<LockableSignInProvider, FeatureLock>> = {}
    for (const result of results) {
        for (const [provider, lock] of Object.entries(result) as [
            LockableSignInProvider,
            FeatureLock,
        ][]) {
            if (lock && !locks[provider]) locks[provider] = lock
        }
    }
    return locks
}
