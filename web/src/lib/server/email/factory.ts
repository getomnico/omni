import type { EmailProvider } from './types'
import { ResendEmailProvider } from './providers/resend'
import { SMTPEmailProvider } from './providers/smtp'
import { ACSEmailProvider } from './providers/acs'
import { getCurrentProvider, type EmailProviderConfig } from '../db/email-providers'
import { getEnvEmailConfig, getEnvEmailDailyLimit } from './env'
import { DailyLimitedEmailProvider } from './daily-limit'

let emailProvider: EmailProvider | null = null
let providerLoaded = false

export async function getEmailProvider(): Promise<EmailProvider | null> {
    if (providerLoaded) {
        return emailProvider
    }

    const dbProvider = await getCurrentProvider()

    // A provider connected in the admin UI always wins. The environment is only a bootstrap
    // default for when none is connected (see AGENTS.md, "Email").
    const envConfig = dbProvider ? null : getEnvEmailConfig()
    const config = dbProvider
        ? ({
              ...(dbProvider.config as Record<string, unknown>),
              type: dbProvider.providerType,
          } as EmailProviderConfig)
        : envConfig

    if (!config) {
        providerLoaded = true
        return null
    }

    switch (config.type) {
        case 'acs':
            emailProvider = new ACSEmailProvider(config.connectionString, config.senderAddress)
            break
        case 'resend':
            emailProvider = new ResendEmailProvider(config.apiKey, config.fromEmail)
            break
        case 'smtp':
            emailProvider = new SMTPEmailProvider({
                host: config.host,
                port: config.port,
                user: config.user,
                password: config.password,
                secure: config.secure,
                fromEmail: config.fromEmail,
            })
            break
    }

    const limit = envConfig ? getEnvEmailDailyLimit() : 0
    if (emailProvider && limit > 0) {
        emailProvider = new DailyLimitedEmailProvider(emailProvider, limit)
    }

    providerLoaded = true
    return emailProvider
}

export function resetEmailProvider(): void {
    emailProvider = null
    providerLoaded = false
}
