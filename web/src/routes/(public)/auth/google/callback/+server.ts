import { redirect } from '@sveltejs/kit'
import { GoogleOAuthService } from '$lib/server/oauth/google'
import { AccountLinkingService } from '$lib/server/oauth/accountLinking'
import { startSession } from '$lib/server/auth'
import type { RequestHandler } from './$types'
import { logger } from '$lib/server/logger'
import {
    anonymousActor,
    emitEvent,
    requestContext,
    requestInfo,
    userActor,
    type LoginFailureReason,
} from '$lib/server/extensions/events'

function getErrorRedirect(error: unknown): string {
    if (error instanceof Error) {
        if (error.message.includes('domain')) {
            return '/login?error=domain_not_approved'
        } else if (error.message.includes('already linked')) {
            return '/login?error=account_already_linked'
        } else if (error.message.includes('email address')) {
            return '/login?error=email_mismatch'
        }
    }

    return '/login?error=oauth_error'
}

export const GET: RequestHandler = async (event) => {
    const { url } = event
    // Extract OAuth parameters from the callback URL
    const code = url.searchParams.get('code')
    const state = url.searchParams.get('state')
    const error = url.searchParams.get('error')
    const emitFailure = async (reason: LoginFailureReason) =>
        await emitEvent('auth.login', {
            ...requestContext(event, anonymousActor),
            method: 'google',
            success: false,
            reason,
            attemptedEmail: null,
        })

    // Handle OAuth errors
    if (error) {
        const errorDescription = url.searchParams.get('error_description') || 'Unknown OAuth error'
        logger.error('OAuth callback error:', errorDescription)
        await emitFailure('provider_error')
        redirect(302, '/login?error=oauth_error')
    }

    // Validate required parameters
    if (!code || !state) {
        logger.error('Missing required OAuth parameters')
        await emitFailure('provider_error')
        redirect(302, '/login?error=invalid_oauth_response')
    }

    let successUrl: string

    try {
        // Exchange authorization code for tokens
        const { tokens, state: oauthState } = await GoogleOAuthService.exchangeCodeForTokens(
            code,
            state,
        )

        // Fetch user profile from Google
        const profile = await GoogleOAuthService.fetchUserProfile(tokens.access_token)

        // Authenticate or create user account
        const { user, isNewUser, isLinkedAccount } =
            await AccountLinkingService.authenticateOrCreateUser(
                'google',
                profile,
                tokens,
                requestInfo(event),
            )

        await startSession(event, user.id, 'google', false)

        const actor = userActor(user)
        await emitEvent('auth.login', {
            ...requestContext(event, actor),
            method: 'google',
            success: true,
            userId: user.id,
        })

        // Determine redirect URL
        let redirectTo = '/'

        if (oauthState.redirect_uri) {
            try {
                const redirectUrl = new URL(oauthState.redirect_uri)
                if (redirectUrl.origin === url.origin) {
                    redirectTo = oauthState.redirect_uri
                }
            } catch {
                // Invalid redirect URI, use default
            }
        }

        const redirectUrl = new URL(redirectTo, url.origin)
        if (isNewUser) {
            redirectUrl.searchParams.set('welcome', 'true')
        }
        if (isLinkedAccount) {
            redirectUrl.searchParams.set('linked', 'google')
        }

        logger.info(`Google OAuth authentication successful for user: ${user.email} (${user.id})`)
        successUrl = redirectUrl.toString()
    } catch (error) {
        logger.error('OAuth callback error:', error)
        await emitFailure(
            error instanceof Error && error.message.includes('domain')
                ? 'domain_not_approved'
                : 'error',
        )
        redirect(302, getErrorRedirect(error))
    }

    redirect(302, successUrl)
}

// Handle POST requests as well (some OAuth flows might use POST)
export const POST: RequestHandler = GET
