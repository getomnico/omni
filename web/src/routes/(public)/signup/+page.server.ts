import { fail, redirect } from '@sveltejs/kit'
import { hash } from '@node-rs/argon2'
import { startSession } from '$lib/server/auth.js'
import { DomainService } from '$lib/server/domains.js'
import { userRepository } from '$lib/server/db/users'
import { createFirstAdmin } from '$lib/server/users'
import { SystemFlags } from '$lib/server/system-flags'
import { emitEvent, requestContext, requestInfo, userActor } from '$lib/server/extensions/events'
import type { Actions, PageServerLoad } from './$types.js'

export const load: PageServerLoad = async ({ locals }) => {
    if (locals.user) {
        throw redirect(302, '/')
    }

    return {
        isFirstUser: !(await SystemFlags.isInitialized()),
    }
}

const closed = { error: 'Ask an Omni admin to add you.', email: '' }

export const actions: Actions = {
    default: async (event) => {
        const { request } = event
        // This form only creates the first admin. It can't prove that someone owns the address they
        // type, so everyone else is added by an admin or joins through single sign-on.
        if (await SystemFlags.isInitialized()) {
            return fail(403, closed)
        }

        const formData = await request.formData()
        const email = formData.get('email') as string
        const password = formData.get('password') as string
        const confirmPassword = formData.get('confirmPassword') as string

        // Basic validation
        if (!email || !password || !confirmPassword) {
            return fail(400, {
                error: 'All fields are required.',
                email,
            })
        }

        if (
            typeof email !== 'string' ||
            typeof password !== 'string' ||
            typeof confirmPassword !== 'string'
        ) {
            return fail(400, {
                error: 'Invalid form data.',
                email,
            })
        }

        // Email validation
        const emailRegex = /^[^\s@]+@[^\s@]+\.[^\s@]+$/
        if (!emailRegex.test(email)) {
            return fail(400, {
                error: 'Please enter a valid email address.',
                email,
            })
        }

        // Password validation
        if (password.length < 8) {
            return fail(400, {
                error: 'Password must be at least 8 characters long.',
                email,
            })
        }

        if (password !== confirmPassword) {
            return fail(400, {
                error: 'Passwords do not match.',
                email,
            })
        }

        try {
            // Check if email already exists
            const emailExists = await userRepository.emailExists(email)
            if (emailExists) {
                return fail(400, {
                    error: 'An account with this email already exists.',
                    email,
                })
            }

            // Hash password
            const passwordHash = await hash(password, {
                memoryCost: 65536,
                timeCost: 3,
                outputLen: 32,
                parallelism: 1,
            })

            // Extract domain from email
            const domain = DomainService.extractDomainFromEmail(email.toLowerCase())

            // Create user
            const newUser = await createFirstAdmin({
                email,
                passwordHash,
                method: 'signup',
                authMethod: 'password',
                request: requestInfo(event),
            })
            if (!newUser) return fail(403, closed)
            const newUserId = newUser.id

            // Approve the first admin's domain and mark the system as initialized
            if (domain) {
                await DomainService.autoApproveDomainForAdmin(newUserId)
                await SystemFlags.markAsInitialized()
            }

            await startSession(event, newUserId, 'password', false)

            await emitEvent('auth.login', {
                ...requestContext(event, userActor(newUser)),
                method: 'password',
                success: true,
                userId: newUserId,
            })
        } catch (error) {
            console.error('Registration error:', error)
            return fail(500, {
                error: 'An unexpected error occurred. Please try again.',
                email,
            })
        }

        throw redirect(302, '/setup')
    },
}
