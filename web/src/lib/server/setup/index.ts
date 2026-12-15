import { serverExtensions } from '$lib/server/extensions/registry'
import type { OmniServerExtension } from '$lib/server/extensions/types'
import type { SetupAudience, SetupStep } from '$lib/setup/types'
import { chatRepository } from '$lib/server/db/chats'
import { coreSetupSteps } from './core-steps'
import { getSetupState, setSetupState } from './state'
import type { SetupStepContext, SetupStepDefinition } from './types'

export interface ResolvedSetupStep {
    definition: SetupStepDefinition
    step: SetupStep
}

export function setupAudienceFor(user: SetupStepContext['user']): SetupAudience {
    return user.role === 'admin' ? 'admin' : 'member'
}

/** Core steps plus extension steps, in order. An extension step with a core step's id replaces it. */
export function setupStepDefinitions(
    extensions: OmniServerExtension[] = serverExtensions,
    core: SetupStepDefinition[] = coreSetupSteps,
): SetupStepDefinition[] {
    const byId = new Map(core.map((definition) => [definition.id, definition]))
    for (const definition of extensions.flatMap((ext) => ext.setupSteps ?? [])) {
        byId.set(definition.id, definition)
    }
    return [...byId.values()].sort((a, b) => a.order - b.order)
}

/**
 * The steps that apply to this user, with whether each is done. A step whose
 * status fails is left out, so one broken step can't block setup.
 */
export async function listSetupSteps(
    ctx: SetupStepContext,
    audience: SetupAudience,
    definitions: SetupStepDefinition[] = setupStepDefinitions(),
): Promise<ResolvedSetupStep[]> {
    const resolved = await Promise.all(
        definitions
            .filter((definition) => definition.audience === audience)
            .map(async (definition): Promise<ResolvedSetupStep | null> => {
                try {
                    const status = await definition.status(ctx)
                    if (!status.applies) return null
                    return {
                        definition,
                        step: {
                            id: definition.id,
                            audience: definition.audience,
                            label: definition.label,
                            title: definition.title,
                            description: definition.description,
                            optional: definition.optional,
                            done: status.done,
                        },
                    }
                } catch (err) {
                    ctx.logger.warn('Setup step status failed', {
                        stepId: definition.id,
                        error: err instanceof Error ? err : String(err),
                    })
                    return null
                }
            }),
    )
    return resolved.filter((step): step is ResolvedSetupStep => step !== null)
}

/**
 * Admins need setup until every required step is done. Members need it while
 * any of their steps is left, since all of them are their own accounts.
 */
export function needsSetup(audience: SetupAudience, steps: SetupStep[]): boolean {
    return audience === 'admin'
        ? steps.some((step) => !step.optional && !step.done)
        : steps.some((step) => !step.done)
}

/**
 * Where to send someone who hasn't seen setup yet, or null. It sends each
 * person at most once: opening setup records it. A workspace that is already
 * set up is marked finished, so the check doesn't run again.
 */
export async function setupRedirect(ctx: SetupStepContext): Promise<string | null> {
    const audience = setupAudienceFor(ctx.user)
    if ((await getSetupState(audience, ctx.user.id)) !== null) return null
    // Members who were already using Omni before setup existed shouldn't be interrupted.
    const alreadyActive =
        audience === 'member' &&
        (await chatRepository.getByUserId(ctx.user.id, { limit: 1 })).length > 0
    const steps = await listSetupSteps(ctx, audience)
    if (
        !alreadyActive &&
        needsSetup(
            audience,
            steps.map(({ step }) => step),
        )
    )
        return '/setup'
    await setSetupState(audience, ctx.user.id, 'finished')
    return null
}

/** The steps to show in the home page reminder, or null when there's nothing to finish. */
export async function unfinishedSetup(ctx: SetupStepContext): Promise<SetupStep[] | null> {
    const audience = setupAudienceFor(ctx.user)
    if ((await getSetupState(audience, ctx.user.id)) !== 'started') return null
    const steps = (await listSetupSteps(ctx, audience)).map(({ step }) => step)
    return steps.some((step) => !step.done) ? steps : null
}
