import { error, redirect } from '@sveltejs/kit'
import { createSession, generateSessionToken, setSessionTokenCookie } from '$lib/server/auth.js'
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
    const { url, cookies } = event
    const issuer = signInTokenIssuer()
    if (issuer === null) throw error(404, 'Not found')

    const token = url.searchParams.get('token')
    if (!token) throw error(400, 'This sign-in link is missing its token.')

    const failed = (reason: LoginFailureReason, attemptedEmail: string | null) =>
        emitEvent('auth.login', {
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
        failed('invalid_token', null)
        throw error(400, 'This sign-in link is invalid or has expired. Go back and try again.')
    }
    const { claims } = result
    if (!(await claimSignInToken(issuer, claims, now))) {
        failed('invalid_token', claims.email)
        throw error(400, 'This sign-in link was already used. Go back and try again.')
    }

    const user = await userRepository.findByEmail(claims.email)
    if (!user) {
        failed('unknown_user', claims.email)
        throw error(403, `There is no account for ${claims.email} here. Ask an admin to add you.`)
    }
    if (!user.isActive) {
        failed('account_inactive', claims.email)
        throw error(403, 'Your account has been deactivated. Please contact an administrator.')
    }

    const sessionToken = generateSessionToken()
    const session = await createSession(sessionToken, user.id)
    setSessionTokenCookie(cookies, sessionToken, session.expiresAt)
    emitEvent('auth.login', {
        ...requestContext(event, userActor(user)),
        method: 'sign_in_token',
        success: true,
        userId: user.id,
    })

    throw redirect(302, safeLocalPath(url.searchParams.get('next')) ?? '/')
}
