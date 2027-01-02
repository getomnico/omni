<script lang="ts">
    import { enhance } from '$app/forms'
    import {
        SaveBar,
        Section,
        SettingRow,
        SettingRows,
        UnsavedChangesGuard,
    } from '$lib/components/app'
    import SourcePauseRow from '$lib/components/sources/source-pause-row.svelte'
    import { Switch } from '$lib/components/ui/switch'
    import { untrack } from 'svelte'
    import type { PageProps } from './$types'

    let { data }: PageProps = $props()

    const isNoSync = $derived(
        data.source.sourceType === 'salesforce' &&
            typeof data.source.config === 'object' &&
            data.source.config !== null &&
            !Array.isArray(data.source.config) &&
            (data.source.config as Record<string, unknown>).sync_enabled === false,
    )

    let enabled = $state(untrack(() => data.source.isActive))
    let originalEnabled = untrack(() => data.source.isActive)

    let isSubmitting = $state(false)
    let hasUnsavedChanges = $derived(enabled !== originalEnabled)
    let skipUnsavedCheck = $state(false)
</script>

<UnsavedChangesGuard dirty={hasUnsavedChanges} bypass={skipUnsavedCheck} />

<svelte:head>
    <title>{data.source.name} - Sources - Omni</title>
</svelte:head>

<div class="space-y-10">
    <form
        method="POST"
        class="space-y-10"
        use:enhance={() => {
            isSubmitting = true
            return async ({ result, update }) => {
                if (result.type === 'redirect') {
                    skipUnsavedCheck = true
                    hasUnsavedChanges = false
                }

                await update()
                isSubmitting = false
            }
        }}>
        <Section title="Sync">
            <SettingRows>
                {#if isNoSync}
                    <SettingRow
                        label="Actions enabled"
                        description="Omni reads records live and does not index them."
                        for="enabled">
                        <Switch id="enabled" name="enabled" bind:checked={enabled} />
                    </SettingRow>
                {:else}
                    <SourcePauseRow bind:enabled />
                {/if}
            </SettingRows>
        </Section>

        <SaveBar
            dirty={hasUnsavedChanges}
            saving={isSubmitting}
            onDiscard={() => {
                enabled = originalEnabled
            }} />
    </form>
</div>
