import { fail } from '@sveltejs/kit'
import { eq, or, like, count } from 'drizzle-orm'
import { db } from '$lib/server/db'
import * as table from '$lib/server/db/schema'
import { requireAdmin } from '$lib/server/authHelpers'
import { hashPassword, generateSecurePassword } from '$lib/server/password-utils'
import { userRepository } from '$lib/server/db/users'
import { emitEvent, requestContext, requestInfo, userActor } from '$lib/server/extensions/events'
import { createUser, setUserActive, updateUserProfile, type UserRole } from '$lib/server/users'
import { twoFactorRepository } from '$lib/server/db/two-factor'
import { resetTwoFactor } from '$lib/server/two-factor'
import { revokeAllDesktopDevices } from '$lib/server/desktop'
import { getEmailProvider } from '$lib/server/email/factory'
import { app } from '$lib/server/config'
import { sendInvite } from '$lib/server/invites'
import type { PageServerLoad, Actions } from './$types'
import { deleteUser } from '$lib/server/delete-user'
import { emitAdminEvent, emitSourceEvent } from '$lib/server/extensions/admin-events'

export const load: PageServerLoad = async ({ locals, url }) => {
    requireAdmin(locals)

    const searchQuery = url.searchParams.get('search') || ''

    let usersQuery = db
        .select({
            id: table.user.id,
            email: table.user.email,
            role: table.user.role,
            isActive: table.user.isActive,
            mustChangePassword: table.user.mustChangePassword,
            lastActiveAt: table.user.lastActiveAt,
            createdAt: table.user.createdAt,
            updatedAt: table.user.updatedAt,
        })
        .from(table.user)

    if (searchQuery) {
        usersQuery = usersQuery.where(or(like(table.user.email, `%${searchQuery}%`)))
    }

    const [rows, withSecondFactor, emailProvider] = await Promise.all([
        usersQuery.orderBy(table.user.createdAt),
        twoFactorRepository.listUserIdsWithSecondFactor(),
        getEmailProvider(),
    ])
    const users = rows.map((row) => ({ ...row, twoFactor: withSecondFactor.has(row.id) }))

    return {
        users,
        searchQuery,
        emailEnabled: emailProvider !== null,
    }
}

export const actions: Actions = {
    resetTwoFactor: async (event) => {
        const { request, locals } = event
        const { user: currentUser } = requireAdmin(locals)
        const userId = (await request.formData()).get('userId')
        if (typeof userId !== 'string' || !userId) {
            return fail(400, { error: 'User ID is required' })
        }
        if (userId === currentUser.id) {
            return fail(400, {
                error: 'Manage your own two-step verification in Security settings',
            })
        }
        const target = await userRepository.findById(userId)
        if (!target) {
            return fail(404, { error: 'User not found' })
        }
        await resetTwoFactor(userId)
        await revokeAllDesktopDevices(userId)
        await emitAdminEvent(event, 'user.twoFactorReset', { userId, email: target.email })
        return { success: true, action: 'resetTwoFactor' }
    },

    createUser: async (event) => {
        const { request, locals } = event
        const { user: currentUser } = requireAdmin(locals)

        const formData = await request.formData()
        const email = formData.get('email') as string
        const role = (formData.get('role') as string) || 'user'

        if (!email) {
            return fail(400, { error: 'Email is required', field: 'email' })
        }

        const emailRegex = /^[^\s@]+@[^\s@]+\.[^\s@]+$/
        if (!emailRegex.test(email)) {
            return fail(400, { error: 'Invalid email address', field: 'email' })
        }

        if (!['admin', 'user', 'viewer'].includes(role)) {
            return fail(400, { error: 'Invalid role', field: 'role' })
        }

        try {
            const emailExists = await userRepository.emailExists(email)
            if (emailExists) {
                return fail(400, {
                    error: 'A user with this email already exists',
                    field: 'email',
                })
            }

            const password = generateSecurePassword()
            const passwordHash = await hashPassword(password)
            const newUserEmail = email.toLowerCase()
            const created = await createUser({
                email: newUserEmail,
                role: role as UserRole,
                method: 'admin',
                authMethod: 'password',
                passwordHash,
                mustChangePassword: true,
                actor: userActor(currentUser),
                request: requestInfo(event),
            })

            const invite = await sendInvite(created, app.publicUrl, currentUser.email)
            if (invite === 'sent') {
                return { success: true, action: 'createUser', email: newUserEmail, invited: true }
            }
            // Without email, the admin shares the temporary password themselves.
            return {
                success: true,
                action: 'createUser',
                email: newUserEmail,
                invited: false,
                inviteFailed: invite === 'failed',
                password,
            }
        } catch (error) {
            console.error('Error creating user:', error)
            return fail(500, { error: 'Failed to create user', field: 'general' })
        }
    },

    resendInvite: async ({ request, locals }) => {
        const { user: currentUser } = requireAdmin(locals)
        const userId = (await request.formData()).get('userId')
        if (typeof userId !== 'string' || !userId) {
            return fail(400, { error: 'User ID is required' })
        }
        const targetUser = await userRepository.findById(userId)
        if (!targetUser) return fail(404, { error: 'User not found' })
        if (targetUser.lastActiveAt) {
            return fail(400, { error: 'This person has already signed in' })
        }
        const invite = await sendInvite(targetUser, app.publicUrl, currentUser.email)
        if (invite === 'no_email') {
            return fail(400, { error: "Email isn't set up, so Omni can't send invites" })
        }
        if (invite === 'failed') return fail(502, { error: "Couldn't send the invite email" })
        return { success: true, action: 'resendInvite' }
    },

    resetPassword: async (event) => {
        const { request, locals } = event
        const { user: currentUser } = requireAdmin(locals)

        const formData = await request.formData()
        const userId = formData.get('userId') as string

        if (!userId) {
            return fail(400, { error: 'User ID is required', field: 'general' })
        }

        if (userId === currentUser.id) {
            return fail(400, {
                error: 'Use Change Password from your profile to update your own password',
                field: 'general',
            })
        }

        try {
            const targetUser = await userRepository.findById(userId)
            if (!targetUser) {
                return fail(404, { error: 'User not found', field: 'general' })
            }

            const newPassword = generateSecurePassword()
            const passwordHash = await hashPassword(newPassword)

            await userRepository.update(userId, {
                passwordHash,
                mustChangePassword: true,
                updatedAt: new Date(),
            })
            await emitAdminEvent(event, 'user.passwordChanged', {
                userId,
                email: targetUser.email,
                method: 'admin_reset',
            })

            return {
                success: true,
                action: 'resetPassword',
                password: newPassword,
                email: targetUser.email,
            }
        } catch (error) {
            console.error('Error resetting password:', error)
            return fail(500, { error: 'Failed to reset password', field: 'general' })
        }
    },

    updateUser: async (event) => {
        const { request, locals } = event
        const { user: currentUser } = requireAdmin(locals)

        const formData = await request.formData()
        const userId = formData.get('userId') as string
        const email = formData.get('email') as string
        const role = formData.get('role') as string

        if (!userId) {
            return fail(400, { error: 'User ID is required', field: 'general' })
        }

        if (!email) {
            return fail(400, { error: 'Email is required', field: 'email' })
        }

        const emailRegex = /^[^\s@]+@[^\s@]+\.[^\s@]+$/
        if (!emailRegex.test(email)) {
            return fail(400, { error: 'Invalid email address', field: 'email' })
        }

        if (!['admin', 'user', 'viewer'].includes(role)) {
            return fail(400, { error: 'Invalid role', field: 'role' })
        }

        try {
            const targetUser = await userRepository.findById(userId)
            if (!targetUser) {
                return fail(404, { error: 'User not found', field: 'general' })
            }

            if (email.toLowerCase() !== targetUser.email) {
                const emailExists = await userRepository.emailExists(email)
                if (emailExists) {
                    return fail(400, {
                        error: 'A user with this email already exists',
                        field: 'email',
                    })
                }
            }

            if (role !== targetUser.role && userId === currentUser.id && role !== 'admin') {
                const [adminCountResult] = await db
                    .select({ count: count() })
                    .from(table.user)
                    .where(eq(table.user.role, 'admin'))

                if (adminCountResult.count === 1) {
                    return fail(400, {
                        error: 'Cannot demote the last admin',
                        field: 'role',
                    })
                }
            }

            const updatedEmail = email.toLowerCase()
            await updateUserProfile({
                userId,
                email: updatedEmail,
                actor: userActor(currentUser),
                request: requestInfo(event),
            })
            await userRepository.update(userId, { role, updatedAt: new Date() })
            if (role !== targetUser.role) {
                await emitEvent('user.roleChanged', {
                    ...requestContext(event, userActor(currentUser)),
                    userId,
                    email: updatedEmail,
                    previousRole: targetUser.role,
                    role,
                })
            }

            return {
                success: true,
                action: 'updateUser',
                message: 'User updated successfully',
            }
        } catch (error) {
            console.error('Error updating user:', error)
            return fail(500, { error: 'Failed to update user', field: 'general' })
        }
    },

    deleteUser: async (event) => {
        const { request, locals } = event
        const { user: currentUser } = requireAdmin(locals)

        const formData = await request.formData()
        const userId = formData.get('userId') as string

        if (!userId) {
            return fail(400, { error: 'User ID is required', field: 'general' })
        }

        if (userId === currentUser.id) {
            return fail(400, {
                error: 'Cannot delete your own account',
                field: 'general',
            })
        }

        try {
            const targetUser = await userRepository.findById(userId)
            if (!targetUser) {
                return fail(404, { error: 'User not found', field: 'general' })
            }

            if (targetUser.role === 'admin') {
                const [adminCountResult] = await db
                    .select({ count: count() })
                    .from(table.user)
                    .where(eq(table.user.role, 'admin'))

                if (adminCountResult.count === 1) {
                    return fail(400, {
                        error: 'Cannot delete the last admin',
                        field: 'general',
                    })
                }
            }

            const result = await deleteUser(userId, currentUser.id)
            if (!result.deleted) {
                const names = result.sharedSources.map((source) => source.name).join(', ')
                return fail(409, {
                    error: `This user set up connections for your organization: ${names}. Deactivate the user instead.`,
                    field: 'general',
                })
            }
            for (const source of result.removedSources) {
                await emitSourceEvent(event, 'source.deleted', source)
            }
            await emitAdminEvent(event, 'user.deleted', {
                userId,
                email: targetUser.email,
                role: targetUser.role,
            })

            return {
                success: true,
                action: 'deleteUser',
                message: 'User deleted successfully',
            }
        } catch (error) {
            console.error('Error deleting user:', error)
            return fail(500, { error: 'Failed to delete user', field: 'general' })
        }
    },

    toggleActive: async (event) => {
        const { request, locals } = event
        const { user: currentUser } = requireAdmin(locals)

        const formData = await request.formData()
        const userId = formData.get('userId') as string

        if (!userId) {
            return fail(400, { error: 'User ID is required', field: 'general' })
        }

        if (userId === currentUser.id) {
            return fail(400, {
                error: 'Cannot deactivate your own account',
                field: 'general',
            })
        }

        try {
            const targetUser = await userRepository.findById(userId)
            if (!targetUser) {
                return fail(404, { error: 'User not found', field: 'general' })
            }

            const isActive = !targetUser.isActive
            await setUserActive({
                userId,
                isActive,
                actor: userActor(currentUser),
                request: requestInfo(event),
            })

            return {
                success: true,
                action: 'toggleActive',
                message: `User ${targetUser.isActive ? 'deactivated' : 'activated'} successfully`,
            }
        } catch (error) {
            console.error('Error toggling user status:', error)
            return fail(500, {
                error: 'Failed to update user status',
                field: 'general',
            })
        }
    },
}
