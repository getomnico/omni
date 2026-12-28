import { db } from '../db'
import { sql } from 'drizzle-orm'
import { UserOAuthCredentialsService } from './userCredentials'
import { isEmailFromApprovedDomain } from '../domains'
import type { OAuthProfile, OAuthTokens } from './types'
import { createUser, updateUserProfile as saveUserProfile } from '../users'
import { userActor, type RequestInfo } from '../extensions/events'
import { logger } from '../logger'

export interface User {
    id: string
    email: string
    name: string
    role: string
    created_at: Date
    updated_at: Date
}

export type OAuthSignInProvider = 'google' | 'okta' | 'entra'

export interface OAuthAuthResult {
    user: User
    isNewUser: boolean
    isLinkedAccount: boolean
}

export class AccountLinkingService {
    static async authenticateOrCreateUser(
        provider: OAuthSignInProvider,
        providerProfile: OAuthProfile,
        tokens: OAuthTokens,
        request: RequestInfo,
    ): Promise<OAuthAuthResult> {
        // First, check if this OAuth account is already linked to a user
        logger.info(`Checking for existing OAuth credential for provider: ${provider}`)
        const existingCredential = await UserOAuthCredentialsService.findByProviderProfile(
            provider,
            providerProfile.id,
        )

        if (existingCredential) {
            // Update tokens and get the user
            logger.info(`Updating tokens for user: ${existingCredential.user_id}`)
            await UserOAuthCredentialsService.updateTokens(
                existingCredential.user_id,
                provider,
                providerProfile.id,
                tokens,
            )

            logger.info(`Fetching user by ID: ${existingCredential.user_id}`)
            const user = await this.getUserById(existingCredential.user_id)
            return {
                user,
                isNewUser: false,
                isLinkedAccount: false,
            }
        }

        // Omni stores addresses in lowercase, and some providers don't.
        const profile = { ...providerProfile, email: providerProfile.email.toLowerCase() }

        // Google says whether the person has proven they own the address. An unproven one must
        // not create an account or get into someone else's. Okta and Entra addresses are set by
        // the organization.
        if (provider === 'google' && profile.email_verified !== true) {
            throw new Error('Google has not verified this account')
        }

        // Check if a user exists with this email
        logger.info(`Checking for existing user with email: ${profile.email}`)
        const existingUser = await this.findUserByEmail(profile.email)

        if (existingUser) {
            // Link the OAuth account to the existing user
            logger.info(`Linking OAuth account to existing user: ${existingUser.id}`)
            await UserOAuthCredentialsService.saveCredentials(
                existingUser.id,
                provider,
                profile,
                tokens,
            )

            // Update user profile with OAuth data if needed
            logger.info(`Updating user profile for user: ${existingUser.id}`)
            await this.updateUserProfile(existingUser, profile, request)

            return {
                user: existingUser,
                isNewUser: false,
                isLinkedAccount: true,
            }
        }

        // Check if the email domain is approved for auto-registration
        logger.info(`Checking if domain is approved for email: ${profile.email}`)
        const isDomainApproved = await isEmailFromApprovedDomain(profile.email)

        if (!isDomainApproved) {
            throw new Error(
                `Registration is not allowed for domain: ${profile.email.split('@')[1]}. ` +
                    'Please contact your administrator to approve your domain.',
            )
        }

        // Create new user with OAuth account
        logger.info(`Creating new user from OAuth profile: ${JSON.stringify(profile)}`)
        const newUser = await this.createUserFromOAuth(provider, profile, request)

        // Save OAuth credentials for the new user
        logger.info(`Saving OAuth credentials for new user: ${newUser.id}`)
        await UserOAuthCredentialsService.saveCredentials(newUser.id, provider, profile, tokens)

        return {
            user: newUser,
            isNewUser: true,
            isLinkedAccount: false,
        }
    }

    static async linkAccountToUser(
        userId: string,
        provider: string,
        profile: OAuthProfile,
        tokens: OAuthTokens,
    ): Promise<void> {
        // Check if this OAuth account is already linked to another user
        const existingCredential = await UserOAuthCredentialsService.findByProviderProfile(
            provider,
            profile.id,
        )

        if (existingCredential && existingCredential.user_id !== userId) {
            throw new Error(`This ${provider} account is already linked to another user.`)
        }

        // Get the user to verify email matches
        const user = await this.getUserById(userId)

        if (user.email !== profile.email) {
            throw new Error(
                'The email address of your OAuth account does not match your current account email.',
            )
        }

        // Save or update the OAuth credentials
        await UserOAuthCredentialsService.saveCredentials(userId, provider, profile, tokens)
    }

    /** Older versions stored some addresses in mixed case. */
    private static async findUserByEmail(email: string): Promise<User | null> {
        const rows = await db.execute(sql`
            SELECT * FROM users WHERE lower(email) = ${email}
            ORDER BY (email = ${email}) DESC LIMIT 1
        `)

        if (!rows.length) {
            return null
        }

        const row = rows[0] as any
        return {
            id: row.id,
            email: row.email,
            name: row.full_name,
            role: row.role,
            created_at: row.created_at,
            updated_at: row.updated_at,
        }
    }

    private static async getUserById(id: string): Promise<User> {
        const rows = await db.execute(sql`
            SELECT * FROM users WHERE id = ${id} LIMIT 1
        `)

        if (!rows.length) {
            throw new Error('User not found')
        }

        const row = rows[0] as any
        return {
            id: row.id,
            email: row.email,
            name: row.full_name,
            role: row.role,
            created_at: row.created_at,
            updated_at: row.updated_at,
        }
    }

    private static async createUserFromOAuth(
        provider: OAuthSignInProvider,
        profile: OAuthProfile,
        request: RequestInfo,
    ): Promise<User> {
        const name =
            profile.name ||
            `${profile.given_name || ''} ${profile.family_name || ''}`.trim() ||
            profile.email

        // Default role is 'user', first user gets 'admin' role
        const firstUserResult = await db.execute(sql`SELECT COUNT(*) as count FROM users`)
        const userCount = parseInt((firstUserResult[0] as any).count)
        const role = userCount === 0 ? 'admin' : 'user'

        const created = await createUser({
            email: profile.email,
            fullName: name,
            role,
            method: provider,
            passwordHash: '',
            request,
        })

        return this.getUserById(created.id)
    }

    private static async updateUserProfile(
        user: User,
        profile: OAuthProfile,
        request: RequestInfo,
    ): Promise<void> {
        // Update name if the OAuth profile has a more complete name
        const oauthName =
            profile.name || `${profile.given_name || ''} ${profile.family_name || ''}`.trim()

        if (oauthName && oauthName !== user.name && oauthName !== user.email) {
            await saveUserProfile({
                userId: user.id,
                fullName: oauthName,
                actor: userActor(user),
                request,
            })
        }
    }
}
