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

export const actions: Actions = {
    update: async ({ request, locals }) => {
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

            await updateAuthProvider(
                'google',
                true,
                { clientId, clientSecret: secretToSave },
                locals.user!.id,
            )

            return { success: true, message: 'Google Auth enabled' }
        }

        // Disabling — preserve existing config but set enabled to false
        const existing = await getGoogleAuthConfig()
        await updateAuthProvider(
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

    updateOkta: async ({ request, locals }) => {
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

            await updateAuthProvider(
                'okta',
                true,
                { oktaDomain, clientId, clientSecret: secretToSave },
                locals.user!.id,
            )

            return { success: true, message: 'Okta SSO enabled' }
        }

        const existing = await getOktaAuthConfig()
        await updateAuthProvider(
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

    updateEntra: async ({ request, locals }) => {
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

            await updateAuthProvider(
                'entra',
                true,
                { tenant, clientId, clientSecret: secretToSave },
                locals.user!.id,
            )

            return { success: true, message: 'Entra SSO enabled' }
        }

        const existing = await getEntraAuthConfig()
        await updateAuthProvider(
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

    updatePassword: async ({ request, locals }) => {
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

        await updateAuthProvider('password', enabled, {}, locals.user!.id)

        return {
            success: true,
            message: enabled
                ? 'Password authentication enabled'
                : 'Password authentication disabled',
        }
    },

    updateTwoFactorRequirement: async ({ request, locals }) => {
        requireAdmin(locals)
        const required = (await request.formData()).get('required') === 'true'
        await setTwoFactorRequired(required)
        return {
            success: true,
            message: required
                ? 'Two-step verification is now required'
                : 'Two-step verification is now optional',
        }
    },
}
