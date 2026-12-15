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
    <title>Configure Notion - {data.source.name}</title>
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
            Only pages and databases that have been explicitly shared with your Notion integration
            are indexed.
        </p>
    </Section>

    <Section title="Setup">
        <ul class="text-muted-foreground list-disc space-y-1 pl-5 text-sm">
            <li>
                Open each Notion page or teamspace to index, click
                <span class="font-medium">… → Add connections</span>, and add this integration.
                Sharing inherits to child pages.
            </li>
            <li>
                On the integration's capabilities page, enable
                <span class="font-medium">Read content</span>, and under
                <span class="font-medium">User capabilities</span> select
                <span class="font-medium"> User information with email addresses </span>. Without
                it, listing workspace members returns 403 and group membership stays empty.
            </li>
        </ul>
    </Section>

    <SaveBar
        dirty={hasUnsavedChanges}
        saving={isSubmitting}
        onDiscard={() => {
            enabled = originalEnabled
        }} />
</form>
