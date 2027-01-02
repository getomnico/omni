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

    <Section
        title="User OAuth"
        description="People sign in with their own account to use Salesforce actions.">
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
                    Sign in once as an admin to link your Salesforce organization.
                </p>
            {/if}
        </div>
    </Section>
</div>
