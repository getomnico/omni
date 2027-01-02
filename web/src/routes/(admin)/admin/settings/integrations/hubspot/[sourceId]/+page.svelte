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
    import type { HubSpotSourceConfig } from '$lib/types'
    import type { PageProps } from './$types'

    let { data }: PageProps = $props()

    const config = data.source.config as HubSpotSourceConfig | null

    let enabled = $state(data.source.isActive)
    let usersViewAllRecords = $state(config?.users_view_all_records === true)

    let isSubmitting = $state(false)
    let hasUnsavedChanges = $state(false)
    let skipUnsavedCheck = $state(false)

    let originalEnabled = data.source.isActive
    let originalUsersViewAllRecords = config?.users_view_all_records === true

    $effect(() => {
        hasUnsavedChanges =
            enabled !== originalEnabled || usersViewAllRecords !== originalUsersViewAllRecords
    })
</script>

<UnsavedChangesGuard dirty={hasUnsavedChanges} bypass={skipUnsavedCheck} />

<svelte:head>
    <title>{data.source.name} - Sources - Omni</title>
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
            All accessible CRM records will be indexed, including contacts, companies, deals,
            tickets, and activities.
        </p>
    </Section>

    <Section title="Access">
        <SettingRows>
            <SettingRow
                label="Everyone in this HubSpot account can view all records"
                description="HubSpot doesn't tell Omni what each person can view. When this is off, only a record's owner and super admins can find it. When it's on, every active HubSpot user can find every record. Changes apply at the next sync."
                for="usersViewAllRecords">
                <Switch
                    id="usersViewAllRecords"
                    name="usersViewAllRecords"
                    bind:checked={usersViewAllRecords} />
            </SettingRow>
        </SettingRows>
    </Section>

    <SaveBar
        dirty={hasUnsavedChanges}
        saving={isSubmitting}
        onDiscard={() => {
            enabled = originalEnabled
            usersViewAllRecords = originalUsersViewAllRecords
        }} />
</form>
