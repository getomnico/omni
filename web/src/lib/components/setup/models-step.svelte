<script lang="ts">
    import { resolve } from '$app/paths'
    import { List, ListRow, Section, SourceLogo } from '$lib/components/app'
    import { Button } from '$lib/components/ui/button'
    import LlmProviderDialog from '$lib/components/providers/llm-provider-dialog.svelte'
    import { Server } from '@lucide/svelte'
    import {
        LLM_PROVIDER_META,
        LLM_PROVIDER_TYPES,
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
    const settingsHref = resolve('/admin/settings/llm')

    let dialogOpen = $state(false)
    let adding = $state<LlmProviderType>('anthropic')

    function connect(type: LlmProviderType) {
        adding = type
        dialogOpen = true
    }

    function modelCount(count: number): string {
        return count === 1 ? '1 model' : `${count} models`
    }
</script>

{#snippet providerLogo(type: LlmProviderType)}
    {@const logo = LLM_PROVIDER_META[type].icon}
    {#if logo}
        <SourceLogo src={logo} />
    {:else}
        <Server class="text-muted-foreground size-5" />
    {/if}
{/snippet}

<div class="space-y-10">
    {#if step.providers.length > 0}
        <Section
            title="Connected providers"
            description={step.defaultModel
                ? `Omni answers with ${step.defaultModel.displayName} from ${step.defaultModel.providerName} unless someone picks another model.`
                : undefined}>
            <List>
                {#each step.providers as provider (provider.id)}
                    <ListRow
                        title={provider.name}
                        meta={modelCount(provider.modelCount)}
                        href={settingsHref}>
                        {#snippet icon()}{@render providerLogo(provider.providerType)}{/snippet}
                    </ListRow>
                {/each}
            </List>
        </Section>
    {/if}

    <Section title={step.providers.length > 0 ? 'More providers' : 'Providers'}>
        <List>
            {#each available as type (type)}
                {@const meta = LLM_PROVIDER_META[type]}
                <ListRow title={meta.label} meta={meta.description}>
                    {#snippet icon()}{@render providerLogo(type)}{/snippet}
                    {#snippet trailing()}
                        <Button
                            variant="outline"
                            size="sm"
                            aria-label="Connect {meta.label}"
                            onclick={() => connect(type)}>
                            Connect
                        </Button>
                    {/snippet}
                </ListRow>
            {/each}
        </List>
    </Section>
</div>

<LlmProviderDialog
    bind:open={dialogOpen}
    initial={emptyLlmProviderForm(adding)}
    editMode={false}
    hasApiKey={false}
    actionPath="/admin/settings/llm" />
