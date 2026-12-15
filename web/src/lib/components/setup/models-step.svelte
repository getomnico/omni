<script lang="ts">
    import { Button } from '$lib/components/ui/button'
    import ConnectorListItem from '$lib/components/connectors/connector-list-item.svelte'
    import LlmProviderDialog from '$lib/components/providers/llm-provider-dialog.svelte'
    import ConnectedRow from './connected-row.svelte'
    import StepHeading from './step-heading.svelte'
    import { Server } from '@lucide/svelte'
    import {
        LLM_PROVIDER_META,
        LLM_PROVIDER_TYPES,
        MONOCHROME_LLM_PROVIDER_TYPES,
        MULTI_INSTANCE_LLM_PROVIDER_TYPES,
        emptyLlmProviderForm,
        type LlmProviderType,
    } from '$lib/llm-providers'
    import type { ModelsStepData } from '$lib/setup/core-steps'
    import type { SetupStepProps } from '$lib/setup/types'

    let { data }: SetupStepProps = $props()

    const step = $derived(data as ModelsStepData)
    const available = $derived(
        LLM_PROVIDER_TYPES.filter(
            (type) =>
                MULTI_INSTANCE_LLM_PROVIDER_TYPES.includes(type) ||
                !step.providers.some((provider) => provider.providerType === type),
        ),
    )

    let dialogOpen = $state(false)
    let adding = $state<LlmProviderType>('anthropic')

    function add(type: LlmProviderType) {
        adding = type
        dialogOpen = true
    }

    function modelCount(count: number): string {
        return count === 1 ? '1 model' : `${count} models`
    }
</script>

<StepHeading
    title="Add a model provider"
    description="Omni needs a model to answer questions. Pick the provider you already use. You can add more later in Settings." />

{#if step.providers.length > 0}
    <div class="-mx-4 mt-6">
        {#each step.providers as provider (provider.id)}
            {@const meta = LLM_PROVIDER_META[provider.providerType]}
            <ConnectedRow
                name={provider.name}
                meta={modelCount(provider.modelCount)}
                icon={meta.icon}
                fallbackIcon={Server}
                invertOnDark={MONOCHROME_LLM_PROVIDER_TYPES.includes(provider.providerType)}>
                {#snippet action()}
                    <Button
                        href="/admin/settings/llm"
                        variant="ghost"
                        size="sm"
                        class="cursor-pointer">
                        Settings
                    </Button>
                {/snippet}
            </ConnectedRow>
        {/each}
    </div>
    {#if step.defaultModel}
        <p class="text-muted-foreground mt-2 text-sm">
            Omni answers with {step.defaultModel.displayName} from {step.defaultModel.providerName}
            unless someone picks another model. You can change this in Settings.
        </p>
    {/if}
    <h2 class="text-muted-foreground mt-8 mb-2 text-sm font-medium">More providers</h2>
{/if}

<div class="-mx-4 {step.providers.length > 0 ? '' : 'mt-6'}">
    {#each available as type (type)}
        {@const meta = LLM_PROVIDER_META[type]}
        <ConnectorListItem
            name={meta.label}
            description={meta.description}
            icon={meta.icon}
            fallbackIcon={Server}
            invertOnDark={MONOCHROME_LLM_PROVIDER_TYPES.includes(type)}
            onclick={() => add(type)} />
    {/each}
</div>

<LlmProviderDialog
    bind:open={dialogOpen}
    initial={emptyLlmProviderForm(adding)}
    editMode={false}
    hasApiKey={false}
    actionPath="/admin/settings/llm" />
