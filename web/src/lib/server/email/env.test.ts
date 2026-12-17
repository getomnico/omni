import { describe, it, expect, vi, beforeEach } from 'vitest'

const mockEnv = vi.hoisted(() => ({}) as Record<string, string>)
vi.mock('$env/dynamic/private', () => ({ env: mockEnv }))

import { getEnvEmailConfig, getEnvEmailDailyLimit } from './env'

describe('default email sender from the environment', () => {
    beforeEach(() => {
        for (const k of Object.keys(mockEnv)) delete mockEnv[k]
    })

    it('is off without a host and a from address', () => {
        expect(getEnvEmailConfig()).toBeNull()
        mockEnv.EMAIL_SMTP_HOST = 'smtp.example.com'
        expect(getEnvEmailConfig()).toBeNull()
    })

    it('reads the SMTP settings', () => {
        Object.assign(mockEnv, {
            EMAIL_SMTP_HOST: 'smtp.example.com',
            EMAIL_FROM: 'Omni <omni@example.com>',
            EMAIL_SMTP_PORT: '465',
            EMAIL_SMTP_USER: 'u',
            EMAIL_SMTP_PASSWORD: 'p',
            EMAIL_SMTP_SECURE: 'true',
        })
        expect(getEnvEmailConfig()).toEqual({
            type: 'smtp',
            host: 'smtp.example.com',
            port: 465,
            user: 'u',
            password: 'p',
            secure: true,
            fromEmail: 'Omni <omni@example.com>',
        })
    })

    it('reads the daily limit', () => {
        expect(getEnvEmailDailyLimit()).toBe(0)
        mockEnv.EMAIL_DAILY_LIMIT = '50'
        expect(getEnvEmailDailyLimit()).toBe(50)
        mockEnv.EMAIL_DAILY_LIMIT = 'x'
        expect(getEnvEmailDailyLimit()).toBe(0)
    })
})
