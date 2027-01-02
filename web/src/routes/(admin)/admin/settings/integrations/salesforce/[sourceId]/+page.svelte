<script lang="ts">
    import { connectorOAuthLinkClick } from '$lib/oauth/connect'
    import { enhance } from '$app/forms'
    import {
        SaveBar,
        Section,
        SettingRow,
        SettingRows,
        StatusBadge,
        UnsavedChangesGuard,
    } from '$lib/components/app'
    import SourcePauseRow from '$lib/components/sources/source-pause-row.svelte'
    import { Button } from '$lib/components/ui/button'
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

    const userReadOAuthUrl = $derived(
        `/api/oauth/start?source_id=${data.source.id}&flow=user_read&return_to=${encodeURIComponent(`/admin/settings/integrations/salesforce/${data.source.id}`)}`,
    )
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
                        description="Turns on Salesforce native read actions for this organization."
                        for="enabled">
                        <Switch id="enabled" name="enabled" bind:checked={enabled} />
                    </SettingRow>
                {:else}
                    <SourcePauseRow bind:enabled />
                {/if}
            </SettingRows>
            <p class="text-muted-foreground mt-3 text-sm">
                {#if isNoSync}
                    Salesforce records are accessed live through agent actions using each user's
                    Salesforce authorization. No Salesforce data is synced or indexed, so there is
                    no sync schedule, manual sync, sync status, or indexed record store for this
                    source.
                {:else}
                    All accessible CRM records will be indexed, including accounts, contacts,
                    opportunities, leads, cases, and tasks.
                {/if}
            </p>
        </Section>

        <SaveBar
            dirty={hasUnsavedChanges}
            saving={isSubmitting}
            onDiscard={() => {
                enabled = originalEnabled
            }} />
    </form>

    <Section
        title="User OAuth"
        description="External Client App credentials used when individual Omni users authorize Salesforce native actions. Stored for this source only and never shared with other Salesforce orgs.">
        {#snippet action()}
            {#if data.oauthApp?.state === 'ready'}
                <div class="flex flex-wrap items-center gap-2">
                    <Button variant="outline" href={data.oauthApp.settingsHref}
                        >Edit OAuth app</Button>
                    <Button
                        variant="outline"
                        href={userReadOAuthUrl}
                        onclick={(e: MouseEvent) => connectorOAuthLinkClick(e, userReadOAuthUrl)}>
                        {data.actionAuth.authorized
                            ? 'Re-authorize Salesforce'
                            : 'Authorize Salesforce'}
                    </Button>
                </div>
            {/if}
        {/snippet}

        <div class="space-y-3">
            <p class="text-muted-foreground text-sm">
                Configure a pre-created External Client App (client ID and secret) or authenticated
                Dynamic Client Registration with an administrator-issued initial access token. The
                registration token is removed after successful registration.
            </p>
            <div class="flex flex-wrap items-center gap-2 text-sm">
                {#if data.actionAuth.authorized}
                    <StatusBadge
                        tone="neutral"
                        label={`Authorized${
                            data.actionAuth.principalEmail
                                ? ` as ${data.actionAuth.principalEmail}`
                                : ''
                        }`} />
                    {#if data.actionAuth.grantedScopes.length > 0}
                        <span class="text-muted-foreground">
                            Scopes: {data.actionAuth.grantedScopes.join(', ')}
                        </span>
                    {/if}
                {:else}
                    <StatusBadge tone="neutral" label="Not authorized for your account" />
                {/if}
            </div>
            {#if isNoSync && !data.actionAuth.authorized}
                <p class="text-muted-foreground text-sm">
                    Authorize this admin account once after setup to verify and bind the Salesforce
                    organization. Other users authorize from chat when they first use an action.
                </p>
            {/if}
        </div>
    </Section>
</div>
