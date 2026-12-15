<script lang="ts">
    import { enhance } from '$app/forms'
    import { SaveBar, Section, SettingRows, UnsavedChangesGuard } from '$lib/components/app'
    import SourcePauseRow from '$lib/components/sources/source-pause-row.svelte'
    import type { PageProps } from './$types'

    let { data }: PageProps = $props()

    let enabled = $state(data.source.isActive)

    let isSubmitting = $state(false)
    let hasUnsavedChanges = $state(false)
    let skipUnsavedCheck = $state(false)

    let originalEnabled = data.source.isActive

    $effect(() => {
        hasUnsavedChanges = enabled !== originalEnabled
    })
</script>

<UnsavedChangesGuard dirty={hasUnsavedChanges} bypass={skipUnsavedCheck} />

<svelte:head>
    <title>Configure GitHub - {data.source.name}</title>
</svelte:head>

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
            <SourcePauseRow bind:enabled />
        </SettingRows>
        <p class="text-muted-foreground mt-3 text-sm">
            All repositories accessible to the connected account will be indexed, including issues,
            pull requests, and discussions.
        </p>
    </Section>

    <SaveBar
        dirty={hasUnsavedChanges}
        saving={isSubmitting}
        onDiscard={() => {
            enabled = originalEnabled
        }} />
</form>
