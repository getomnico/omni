import {
    generateInviteHtml,
    generateInviteText,
    generateMagicLinkHtml,
    generateMagicLinkText,
    generatePasswordResetHtml,
    generatePasswordResetText,
    generateTestEmailHtml,
    generateTestEmailText,
} from './templates'
import { createLogger } from '../logger.js'

const logger = createLogger('email')

export interface EmailResult {
    success: boolean
    messageId?: string
    error?: string
}

export interface SendEmailParams {
    to: string
    subject: string
    html: string
    text?: string
}

export interface InviteEmailParams {
    email: string
    /** Where the invitee goes next: the choose-a-password link, or the sign-in page. */
    url: string
    appUrl: string
    invitedBy: string
    /** True when the link lets them choose their first password. */
    setsPassword: boolean
    expiresInDays: number
}

export abstract class EmailProvider {
    abstract send(params: SendEmailParams): Promise<EmailResult>

    abstract testConnection(): Promise<boolean>

    protected async sendAndLog(params: SendEmailParams): Promise<EmailResult> {
        logger.info(`Sending email to=${params.to} subject="${params.subject}"`)
        const result = await this.send(params)
        if (result.success) {
            logger.info(`Email sent to=${params.to} messageId=${result.messageId}`)
        } else {
            logger.error(`Email failed to=${params.to}`, { error: result.error })
        }
        return result
    }

    async sendMagicLink(
        email: string,
        magicLinkUrl: string,
        isNewUser: boolean = false,
    ): Promise<EmailResult> {
        const subject = isNewUser
            ? 'Welcome to Omni - Complete your account setup'
            : 'Your Omni login link'

        return this.sendAndLog({
            to: email,
            subject,
            html: generateMagicLinkHtml(magicLinkUrl, email, isNewUser),
            text: generateMagicLinkText(magicLinkUrl, email, isNewUser),
        })
    }

    async sendPasswordReset(
        email: string,
        resetUrl: string,
        expiresInMinutes: number,
    ): Promise<EmailResult> {
        return this.sendAndLog({
            to: email,
            subject: 'Reset your Omni password',
            html: generatePasswordResetHtml(resetUrl, email, expiresInMinutes),
            text: generatePasswordResetText(resetUrl, email, expiresInMinutes),
        })
    }

    async sendInvite(params: InviteEmailParams): Promise<EmailResult> {
        return this.sendAndLog({
            to: params.email,
            subject: `${params.invitedBy} added you to Omni`,
            html: generateInviteHtml(params),
            text: generateInviteText(params),
        })
    }

    async sendTestEmail(email: string): Promise<EmailResult> {
        return this.sendAndLog({
            to: email,
            subject: 'Omni - Test Email',
            html: generateTestEmailHtml(email),
            text: generateTestEmailText(email),
        })
    }
}
