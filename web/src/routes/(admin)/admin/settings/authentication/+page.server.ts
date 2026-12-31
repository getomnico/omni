import { fail } from '@sveltejs/kit'
import type { PageServerLoad, Actions } from './$types'
import { requireAdmin } from '$lib/server/authHelpers'
import {
    getGoogleAuthConfig,
    getOktaAuthConfig,
    getEntraAuthConfig,
    isPasswordAuthEnabled,
    updateAuthProvider,
} from '$lib/server/db/auth-providers'
import { loadOktaOAuthService } from '$lib/server/oauth/okta'
import { loadEntraOAuthService } from '$lib/server/oauth/entra'
import { UserOAuthCredentialsService } from '$lib/server/oauth/userCredentials'
import { isTwoFactorRequired, setTwoFactorRequired } from '$lib/server/two-factor'
import { serverExtensions } from '$lib/server/extensions/registry'
import { loadSignInProviderLocks } from '$lib/server/extensions/layout'
import type { LockableSignInProvider } from '$lib/server/extensions/types'
import type { Logger } from '$lib/server/logger'
import { emitSettingsChanged, type AdminRequest } from '$lib/server/extensions/admin-events'
import { getAuthProvider } from '$lib/server/db/auth-providers'
import { getTypedGlobal, GLOBAL_CONFIGURATION_KEYS } from '$lib/server/db/configuration'

/** Turning on a locked provider is refused, even if the page didn't show the lock. */
async function lockedError(
    provider: LockableSignInProvider,
    logger: Logger,
): Promise<string | null> {
    const lock = (await loadSignInProviderLocks(serverExtensions, logger, { failClosed: true }))[
        provider
    ]
    return lock ? lock.reason : null
}

export const load: PageServerLoad = async ({ locals }) => {
    requireAdmin(locals)

    const google = await getGoogleAuthConfig()
    const okta = await getOktaAuthConfig()
    const entra = await getEntraAuthConfig()
    const oktaSsoAvailable = (await loadOktaOAuthService()) !== null
    const entraSsoAvailable = (await loadEntraOAuthService()) !== null
    const passwordAuthEnabled = await isPasswordAuthEnabled()
    const twoFactorRequired = await isTwoFactorRequired()
    const locks = await loadSignInProviderLocks(serverExtensions, locals.logger)

    return {
        locks,
        passwordAuthEnabled,
        twoFactorRequired,
        google: google
            ? {
                  enabled: google.enabled,
                  clientId: google.clientId,
                  hasClientSecret: !!google.clientSecret,
              }
            : { enabled: false, clientId: '', hasClientSecret: false },
        oktaSsoAvailable,
        okta: okta
            ? {
                  enabled: okta.enabled,
                  oktaDomain: okta.oktaDomain,
                  clientId: okta.clientId,
                  hasClientSecret: !!okta.clientSecret,
              }
            : null,
        entraSsoAvailable,
        entra: entra
            ? {
                  enabled: entra.enabled,
                  tenant: entra.tenant,
                  clientId: entra.clientId,
                  hasClientSecret: !!entra.clientSecret,
              }
            : null,
    }
}

async function saveAuthProvider(
    event: AdminRequest,
    provider: 'google' | 'okta' | 'entra' | 'password',
    enabled: boolean,
    config: Record<string, unknown>,
    updatedBy: string,
): Promise<void> {
    const before = await getAuthProvider(provider)
    await updateAuthProvider(provider, enabled, config, updatedBy)
    await emitSettingsChanged(event, {
        area: 'authentication',
        setting: provider,
        before: {
            ...(before?.config as Record<string, unknown> | undefined),
            // Password sign-in is on until someone turns it off.
            enabled: before?.enabled ?? provider === 'password',
        },
        after: { ...config, enabled },
        safe: ['enabled'],
    })
}

export const actions: Actions = {
    update: async (event) => {
        const { request, locals } = event
        requireAdmin(locals)

        const formData = await request.formData()
        const enabled = formData.get('enabled') === 'true'
        const clientId = (formData.get('clientId') as string)?.trim() || ''
        const clientSecret = (formData.get('clientSecret') as string) || ''

        if (enabled) {
            if (!clientId) {
                return fail(400, { error: 'Client ID is required when enabling Google Auth' })
            }

            // If no new secret provided, preserve the existing one
            const existing = await getGoogleAuthConfig()
            const secretToSave = clientSecret || existing?.clientSecret || ''

            if (!secretToSave) {
                return fail(400, {
                    error: 'Client Secret is required when enabling Google Auth',
                })
            }

            await saveAuthProvider(
                event,
                'google',
                true,
                { clientId, clientSecret: secretToSave },
                locals.user!.id,
            )

            return { success: true, message: 'Google Auth enabled' }
        }

        // Disabling — preserve existing config but set enabled to false
        const existing = await getGoogleAuthConfig()
        await saveAuthProvider(
            event,
            'google',
            false,
            {
                clientId: clientId || existing?.clientId || '',
                clientSecret: clientSecret || existing?.clientSecret || '',
            },
            locals.user!.id,
        )

        return { success: true, message: 'Google Auth disabled' }
    },

    updateOkta: async (event) => {
        const { request, locals } = event
        requireAdmin(locals)

        const formData = await request.formData()
        const enabled = formData.get('enabled') === 'true'
        if (enabled) {
            const locked = await lockedError('okta', locals.logger)
            if (locked) return fail(403, { error: locked })
        }
        const oktaDomain = (formData.get('oktaDomain') as string)?.trim() || ''
        const clientId = (formData.get('clientId') as string)?.trim() || ''
        const clientSecret = (formData.get('clientSecret') as string) || ''

        if (enabled) {
            if (!oktaDomain) {
                return fail(400, { error: 'Okta Domain is required when enabling Okta SSO' })
            }
            if (!clientId) {
                return fail(400, { error: 'Client ID is required when enabling Okta SSO' })
            }

            const existing = await getOktaAuthConfig()
            const secretToSave = clientSecret || existing?.clientSecret || ''

            if (!secretToSave) {
                return fail(400, {
                    error: 'Client Secret is required when enabling Okta SSO',
                })
            }

            await saveAuthProvider(
                event,
                'okta',
                true,
                { oktaDomain, clientId, clientSecret: secretToSave },
                locals.user!.id,
            )

            return { success: true, message: 'Okta SSO enabled' }
        }

        const existing = await getOktaAuthConfig()
        await saveAuthProvider(
            event,
            'okta',
            false,
            {
                oktaDomain: oktaDomain || existing?.oktaDomain || '',
                clientId: clientId || existing?.clientId || '',
                clientSecret: clientSecret || existing?.clientSecret || '',
            },
            locals.user!.id,
        )

        return { success: true, message: 'Okta SSO disabled' }
    },

    updateEntra: async (event) => {
        const { request, locals } = event
        requireAdmin(locals)

        const formData = await request.formData()
        const enabled = formData.get('enabled') === 'true'
        if (enabled) {
            const locked = await lockedError('entra', locals.logger)
            if (locked) return fail(403, { error: locked })
        }
        const tenant = (formData.get('tenant') as string)?.trim()
        const clientId = (formData.get('clientId') as string)?.trim()
        const clientSecret = (formData.get('clientSecret') as string) || ''

        if (enabled) {
            if (!tenant) {
                return fail(400, { error: 'Tenant ID is required when enabling Entra SSO' })
            }
            if (!clientId) {
                return fail(400, { error: 'Client ID is required when enabling Entra SSO' })
            }

            const existing = await getEntraAuthConfig()
            const secretToSave = clientSecret || existing?.clientSecret

            if (!secretToSave) {
                return fail(400, {
                    error: 'Client Secret is required when enabling Entra SSO',
                })
            }

            await saveAuthProvider(
                event,
                'entra',
                true,
                { tenant, clientId, clientSecret: secretToSave },
                locals.user!.id,
            )

            return { success: true, message: 'Entra SSO enabled' }
        }

        const existing = await getEntraAuthConfig()
        await saveAuthProvider(
            event,
            'entra',
            false,
            {
                tenant: tenant || existing?.tenant || '',
                clientId: clientId || existing?.clientId || '',
                clientSecret: clientSecret || existing?.clientSecret || '',
            },
            locals.user!.id,
        )

        return { success: true, message: 'Entra SSO disabled' }
    },

    updatePassword: async (event) => {
        const { request, locals } = event
        requireAdmin(locals)

        const formData = await request.formData()
        const enabled = formData.get('enabled') === 'true'

        if (!enabled) {
            const google = await getGoogleAuthConfig()
            const okta = await getOktaAuthConfig()
            const entra = await getEntraAuthConfig()
            const googleEnabled = google?.enabled ?? false
            const oktaEnabled = okta?.enabled ?? false
            const entraEnabled = entra?.enabled ?? false

            if (!googleEnabled && !oktaEnabled && !entraEnabled) {
                return fail(400, {
                    error: 'Cannot disable password authentication when no other authentication method is enabled.',
                })
            }

            const oauthCredentials = await UserOAuthCredentialsService.getUserOAuthCredentials(
                locals.user!.id,
            )
            if (oauthCredentials.length === 0) {
                return fail(400, {
                    error: 'You must sign in with an SSO provider at least once before disabling password authentication, to avoid locking yourself out.',
                })
            }
        }

        await saveAuthProvider(event, 'password', enabled, {}, locals.user!.id)

        return {
            success: true,
            message: enabled
                ? 'Password authentication enabled'
                : 'Password authentication disabled',
        }
    },

    updateTwoFactorRequirement: async (event) => {
        const { request, locals } = event
        requireAdmin(locals)
        const required = (await request.formData()).get('required') === 'true'
        const before = await getTypedGlobal(GLOBAL_CONFIGURATION_KEYS.REQUIRE_TWO_FACTOR)
        await setTwoFactorRequired(required)
        await emitSettingsChanged(event, {
            area: 'authentication',
            setting: 'two_factor',
            before: { enabled: before?.enabled ?? false },
            after: { enabled: required },
            safe: ['enabled'],
        })
        return {
            success: true,
            message: required
                ? 'Two-step verification is now required'
                : 'Two-step verification is now optional',
        }
    },
}
