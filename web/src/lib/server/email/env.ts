import { env } from '$env/dynamic/private'
import type { SMTPEmailProviderConfig } from '../db/email-providers'

/**
 * The bootstrap default email sender, set in the environment. This is NOT the main way to
 * configure email. Admins connect providers in Settings > Email (the email_providers table),
 * and a connected provider always replaces this. It exists so a deployment, such as Omni
 * Cloud, can send email before any admin has set anything up. See AGENTS.md, "Email".
 *
 * The default email sender, set in the environment. It is used only when the
 * admin hasn't connected a provider, so a deployment can send sign-in links and
 * invitations from the first start.
 *
 * EMAIL_SMTP_HOST and EMAIL_FROM turn it on. EMAIL_SMTP_PORT (587),
 * EMAIL_SMTP_USER, EMAIL_SMTP_PASSWORD and EMAIL_SMTP_SECURE (false) are optional.
 * EMAIL_DAILY_LIMIT, if set, is how many emails the default sender sends a day.
 */
export function getEnvEmailConfig(): SMTPEmailProviderConfig | null {
    const host = env.EMAIL_SMTP_HOST
    const fromEmail = env.EMAIL_FROM
    if (!host || !fromEmail) return null

    const port = parseInt(env.EMAIL_SMTP_PORT || '587', 10)
    return {
        type: 'smtp',
        host,
        port: Number.isNaN(port) ? 587 : port,
        user: env.EMAIL_SMTP_USER ?? '',
        password: env.EMAIL_SMTP_PASSWORD ?? '',
        secure: env.EMAIL_SMTP_SECURE === 'true',
        fromEmail,
    }
}

/** The most emails the default sender sends in one UTC day. 0 means no limit. */
export function getEnvEmailDailyLimit(): number {
    const limit = parseInt(env.EMAIL_DAILY_LIMIT || '0', 10)
    return Number.isNaN(limit) || limit < 0 ? 0 : limit
}
