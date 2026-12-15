<script lang="ts">
    import { toast } from 'svelte-sonner'
    import * as Select from '$lib/components/ui/select'
    import * as ToggleGroup from '$lib/components/ui/toggle-group'
    import {
        InlineAlert,
        PageContainer,
        PageHeader,
        Section,
        SettingRow,
        SettingRows,
    } from '$lib/components/app'
    import { postFormAction } from '$lib/utils/form-action'
    import { formatProviderName } from '$lib/utils/providers.js'
    import type { PageProps } from './$types'

    let { data }: PageProps = $props()

    type Mode = 'off' | 'chat' | 'full'

    const DEFAULT_MODEL = '__default__'

    const modeOptions: { value: Mode; label: string; description: string }[] = [
        { value: 'off', label: 'Off', description: 'Memory is off for all users by default.' },
        {
            value: 'chat',
            label: 'Chat',
            description: 'All users get chat memory by default.',
        },
        {
            value: 'full',
            label: 'Full',
            description: 'Chat memory plus agent run context for all users by default.',
        },
    ]

    let mode = $state<Mode>(data.embedderAvailable ? (data.orgDefault as Mode) : 'off')
    let llmId = $state(data.memoryLlmId)
    let saving = $state(false)

    const groupedModels = $derived(
        Object.entries(
            data.models.reduce<Record<string, typeof data.models>>((acc, model) => {
                acc[model.providerType] ??= []
                acc[model.providerType].push(model)
                return acc
            }, {}),
        ),
    )
    const modelLabel = $derived(
        llmId
            ? (data.models.find((model) => model.id === llmId)?.displayName ?? 'Unknown model')
            : 'Default model',
    )
    const modeDescription = $derived(
        modeOptions.find((option) => option.value === mode)?.description,
    )

    async function save(next: { mode: Mode; llmId: string }) {
        const previous = { mode, llmId }
        mode = next.mode
        llmId = next.llmId
        saving = true
        const outcome = await postFormAction('save', { mode: next.mode, llmId: next.llmId })
        saving = false
        if (outcome.ok) {
            toast.success('Saved')
        } else {
            mode = previous.mode
            llmId = previous.llmId
            toast.error(outcome.error)
        }
    }
</script>

<svelte:head>
    <title>Memory - Settings - Admin - Omni</title>
</svelte:head>

<PageContainer width="narrow">
    <PageHeader
        title="Memory"
        description="The default for what Omni remembers. People can lower it for themselves." />

    <div class="space-y-10">
        {#if !data.embedderAvailable}
            <InlineAlert
                tone="warning"
                title="Memory is unavailable"
                description="Memory needs an embedding provider.">
                {#snippet link()}
                    <a
                        href="/admin/settings/embeddings"
                        class="text-link focus-visible:ring-ring rounded-sm underline-offset-4 outline-none hover:underline focus-visible:ring-2">
                        Open AI providers
                    </a>
                {/snippet}
            </InlineAlert>
        {/if}

        {#if data.embedderAvailable}
            <Section title="Defaults" description="Changes save as you make them.">
                <SettingRows>
                    <SettingRow
                        label="Default mode"
                        description={modeDescription ??
                            'Applies to everyone who has not set a personal preference.'}>
                        <ToggleGroup.Root
                            type="single"
                            value={mode}
                            disabled={!data.embedderAvailable || saving}
                            onValueChange={(value) => {
                                if (value) void save({ mode: value as Mode, llmId })
                            }}
                            aria-label="Default memory mode">
                            {#each modeOptions as option (option.value)}
                                <ToggleGroup.Item value={option.value} class="px-3">
                                    {option.label}
                                </ToggleGroup.Item>
                            {/each}
                        </ToggleGroup.Root>
                    </SettingRow>
                    {#if data.models.length > 0 && mode !== 'off'}
                        <SettingRow
                            label="Memory model"
                            for="memory-model"
                            description="The model that extracts and recalls memories. Embeddings come from the current embedding provider.">
                            <Select.Root
                                type="single"
                                disabled={!data.embedderAvailable || saving}
                                value={llmId || DEFAULT_MODEL}
                                onValueChange={(value) =>
                                    save({ mode, llmId: value === DEFAULT_MODEL ? '' : value })}>
                                <Select.Trigger id="memory-model">{modelLabel}</Select.Trigger>
                                <Select.Content align="end">
                                    <Select.Item value={DEFAULT_MODEL}>Default model</Select.Item>
                                    <Select.Separator />
                                    {#each groupedModels as [provider, providerModels] (provider)}
                                        <Select.Group>
                                            <Select.GroupHeading>
                                                {formatProviderName(provider)}
                                            </Select.GroupHeading>
                                            {#each providerModels as model (model.id)}
                                                <Select.Item value={model.id}>
                                                    {model.displayName}
                                                </Select.Item>
                                            {/each}
                                        </Select.Group>
                                    {/each}
                                </Select.Content>
                            </Select.Root>
                        </SettingRow>
                    {/if}
                </SettingRows>
            </Section>
        {/if}
    </div>
</PageContainer>
