import type { Logger } from '$lib/server/logger'
import type { SetupAudience } from '$lib/setup/types'

export interface SetupStepContext {
    user: Pick<NonNullable<App.Locals['user']>, 'id' | 'email' | 'role'>
    logger: Logger
}

export interface SetupStepStatus {
    /** False hides the step, e.g. when nothing in it is available to this user. */
    applies: boolean
    done: boolean
}

/**
 * A step in the full-screen setup. Its component is registered in the browser
 * under the same `id`, through `OmniExtension.setupSteps` or core's own list.
 */
export interface SetupStepDefinition {
    id: string
    audience: SetupAudience
    label: string
    title: string
    description: string
    /** Lower values come first. */
    order: number
    /** A step that isn't optional must be done before setup counts as finished. */
    optional: boolean
    /** Whether the step is done comes from real configuration, not from clicks in setup. */
    status: (ctx: SetupStepContext) => Promise<SetupStepStatus>
    /** Data for the step's component. Only runs when the step is open. */
    load?: (ctx: SetupStepContext) => Promise<unknown>
}
