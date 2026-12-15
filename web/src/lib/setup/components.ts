import type { Component } from 'svelte'
import { extensions } from '$lib/extensions/registry'
import type { OmniExtension } from '$lib/extensions/types'
import AppsStep from '$lib/components/setup/apps-step.svelte'
import ModelsStep from '$lib/components/setup/models-step.svelte'
import { CORE_SETUP_STEP_IDS } from './core-steps'
import type { SetupStepProps } from './types'

const CORE_COMPONENTS: Record<string, Component<SetupStepProps>> = {
    [CORE_SETUP_STEP_IDS.MODELS]: ModelsStep,
    [CORE_SETUP_STEP_IDS.APPS]: AppsStep,
}

/** The component for a setup step. An extension's component wins over core's for the same id. */
export function setupStepComponent(
    id: string,
    exts: OmniExtension[] = extensions,
): Component<SetupStepProps> | null {
    for (const ext of exts) {
        const component = ext.setupSteps?.[id]
        if (component) return component
    }
    return CORE_COMPONENTS[id] ?? null
}
