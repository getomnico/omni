import { error, redirect } from '@sveltejs/kit'
import { startSession } from '$lib/server/auth.js'
import { getConfig } from '$lib/server/config'
import { userRepository } from '$lib/server/db/users'
import {
    anonymousActor,
    emitEvent,
    requestContext,
    userActor,
    type LoginFailureReason,
} from '$lib/server/extensions/events'
import { claimSignInToken, signInTokenIssuer, verifySignInToken } from '$lib/server/signInTokens'
import type { RequestHandler } from './$types'

function safeLocalPath(value: string | null): string | null {
    if (!value || !value.startsWith('/') || value.startsWith('//') || value.includes('\\')) {
        return null
    }
    return value
}

/**
 * Signs in the user named by a token from the trusted issuer, then opens `next` (a path on this
 * install) or the home page. Users are never created here: the email must belong to an active user.
 */
export const GET: RequestHandler = async (event) => {
    const { url } = event
    const issuer = signInTokenIssuer()
    if (issuer === null) throw error(404, 'Not found')

    const token = url.searchParams.get('token')
    if (!token) throw error(400, 'This sign-in link is missing its token.')

    const failed = async (reason: LoginFailureReason, attemptedEmail: string | null) =>
        await emitEvent('auth.login', {
            ...requestContext(event, anonymousActor),
            method: 'sign_in_token',
            success: false,
            reason,
            attemptedEmail,
        })

    const now = Math.floor(Date.now() / 1000)
    const audience = new URL(getConfig().app.publicUrl).hostname
    const result = verifySignInToken(token, issuer, audience, now)
    if (!result.ok) {
        await failed('invalid_token', null)
        throw error(400, 'This sign-in link is invalid or has expired. Go back and try again.')
    }
    const { claims } = result
    if (!(await claimSignInToken(issuer, claims, now))) {
        await failed('invalid_token', claims.email)
        throw error(400, 'This sign-in link was already used. Go back and try again.')
    }

    const user = await userRepository.findByEmail(claims.email)
    if (!user) {
        await failed('unknown_user', claims.email)
        throw error(403, `There is no account for ${claims.email} here. Ask an admin to add you.`)
    }
    if (!user.isActive) {
        await failed('account_inactive', claims.email)
        throw error(403, 'Your account has been deactivated. Please contact an administrator.')
    }

    // The issuer checked who the user is, as an SSO provider would, so Omni's own 2FA policy
    // doesn't apply to this session.
    await startSession(event, user.id, 'sign_in_token', false)
    await emitEvent('auth.login', {
        ...requestContext(event, userActor(user)),
        method: 'sign_in_token',
        success: true,
        userId: user.id,
    })

    throw redirect(302, safeLocalPath(url.searchParams.get('next')) ?? '/')
}
