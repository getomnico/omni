import { describe, expect, it, vi } from 'vitest'
import type { OmniServerExtension } from '$lib/server/extensions/types'
import { logger } from '$lib/server/logger'
import type { SetupStep } from '$lib/setup/types'
import { listSetupSteps, needsSetup, setupStepDefinitions } from './index'
import type { SetupStepContext, SetupStepDefinition, SetupStepStatus } from './types'

function definition(
    id: string,
    order: number,
    status: SetupStepStatus | Error,
    overrides: Partial<SetupStepDefinition> = {},
): SetupStepDefinition {
    return {
        id,
        audience: 'admin',
        label: id,
        title: id,
        description: id,
        order,
        optional: false,
        status: async () => {
            if (status instanceof Error) throw status
            return status
        },
        ...overrides,
    }
}

function step(id: string, done: boolean, optional = false): SetupStep {
    return { id, audience: 'admin', label: id, title: id, description: id, optional, done }
}

const ctx: SetupStepContext = {
    user: {
        id: 'user-1',
        email: 'admin@example.com',
        role: 'admin',
        isActive: true,
        mustChangePassword: false,
    },
    logger,
}

describe('setupStepDefinitions', () => {
    it('adds extension steps in order and lets one replace a core step', () => {
        const core = [
            definition('models', 10, { applies: true, done: false }),
            definition('apps', 20, { applies: true, done: false }),
        ]
        const extension: OmniServerExtension = {
            id: 'ext',
            setupSteps: [
                definition('sso', 30, { applies: true, done: false }),
                definition('apps', 5, { applies: true, done: true }),
            ],
        }

        const ids = setupStepDefinitions([extension], core).map((d) => [d.id, d.order])

        expect(ids).toEqual([
            ['apps', 5],
            ['models', 10],
            ['sso', 30],
        ])
    })
})

describe('listSetupSteps', () => {
    it('keeps the audience, hides steps that do not apply and skips a failing step', async () => {
        const warn = vi.spyOn(logger, 'warn').mockImplementation(() => {})
        const steps = await listSetupSteps(ctx, 'admin', [
            definition('models', 10, { applies: true, done: true }),
            definition('hidden', 20, { applies: false, done: false }),
            definition('broken', 30, new Error('boom')),
            definition('accounts', 40, { applies: true, done: false }, { audience: 'member' }),
            definition('invite', 50, { applies: true, done: false }, { optional: true }),
        ])

        expect(steps.map(({ step }) => [step.id, step.done, step.optional])).toEqual([
            ['models', true, false],
            ['invite', false, true],
        ])
        expect(warn).toHaveBeenCalledOnce()
        warn.mockRestore()
    })
})

describe('needsSetup', () => {
    it('asks admins to finish only while a required step is left', () => {
        expect(needsSetup('admin', [step('models', true), step('invite', false, true)])).toBe(false)
        expect(needsSetup('admin', [step('models', false), step('invite', true, true)])).toBe(true)
    })

    it('asks members to finish while any step is left', () => {
        expect(needsSetup('member', [step('accounts', false, true)])).toBe(true)
        expect(needsSetup('member', [step('accounts', true, true)])).toBe(false)
        expect(needsSetup('member', [])).toBe(false)
    })
})
