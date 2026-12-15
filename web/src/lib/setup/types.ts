/** Who a setup step is for. Admins set up the workspace; members set up their own accounts. */
export type SetupAudience = 'admin' | 'member'

/** What the setup page knows about one step, sent to the browser. */
export interface SetupStep {
    id: string
    audience: SetupAudience
    /** Short name for the step list, e.g. "Models". */
    label: string
    /** Heading on the welcome page, e.g. "Add a model provider". */
    title: string
    /** One line under the title on the welcome page. */
    description: string
    optional: boolean
    done: boolean
}

/** Props the setup page passes to a step's component. */
export interface SetupStepProps {
    /** The value the step's `load` returned, or undefined if it has none. */
    data: unknown
    done: boolean
}
