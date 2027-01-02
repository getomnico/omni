<script lang="ts">
    import type { Snippet } from 'svelte'
    import { Globe, HardDrive, Mail, Cloud, Plug } from '@lucide/svelte'
    import { toast } from 'svelte-sonner'
    import { goto, invalidateAll } from '$app/navigation'
    import {
        ConfirmDialog,
        InlineAlert,
        PageContainer,
        PageHeader,
        Section,
        SettingRow,
        SettingRows,
        SourceLogo,
        StatusBadge,
    } from '$lib/components/app'
    import SourceSyncIntervalSetting from '$lib/components/sources/source-sync-interval-card.svelte'
    import SyncRunHistory from '$lib/components/sources/sync-run-history.svelte'
    import SourceWriteToolsCard from '$lib/components/sources/source-write-tools-card.svelte'
    import ToolsSection from '$lib/components/sources/tools-section.svelte'
    import { page } from '$app/state'
    import { Button } from '$lib/components/ui/button'
    import * as DropdownMenu from '$lib/components/ui/dropdown-menu'
    import { MoreHorizontal } from '@lucide/svelte'
    import { getSourceIconPath } from '$lib/utils/icons'
    import { getSourceNoun, hasSyncChoices, isSyncDisabledSource } from '$lib/utils/sources'
    import { ENABLE_CONNECTORS_DOCS_URL, sourceRowState } from '$lib/utils/source-status'
    import ConnectorEnableHelp from '$lib/components/connectors/connector-enable-help.svelte'
    import OAuthAppPrompt from '$lib/components/oauth-integrations/oauth-app-prompt.svelte'
    import StartSourceButton from '$lib/components/sources/start-source-button.svelte'
    import { needsEnabling } from '$lib/connector-enablement'
    import type { SourceType } from '$lib/types'
    import type { LayoutData } from './$types.js'

    interface Props {
        data: LayoutData
        children: Snippet
    }

    let { data, children }: Props = $props()
    let showRemoveDialog = $state(false)
    let syncing = $state(false)

    const isSyncDisabled = $derived(data.source ? isSyncDisabledSource(data.source) : false)
    const iconPath = $derived(data.source ? getSourceIconPath(data.source.sourceType) : null)
    const fallbackIcons: Record<string, typeof Plug> = {
        web: Globe,
        local_files: HardDrive,
        imap: Mail,
        paperless_ngx: HardDrive,
        nextcloud: Cloud,
    }
    const FallbackIcon = $derived(
        data.source ? (fallbackIcons[data.source.sourceType] ?? Plug) : Plug,
    )
    const latestRun = $derived(data.syncRuns[0])
    const latestFailedRun = $derived(
        data.syncRuns.find((run) => run.status.toLowerCase() === 'failed'),
    )
    const headerState = $derived(
        data.source
            ? sourceRowState({
                  isActive: data.source.isActive,
                  isRevoked: false,
                  syncDisabled: isSyncDisabled,
                  health: data.health,
                  sync: latestRun ?? null,
                  documentCount: data.documentCount,
                  noun: getSourceNoun(data.source.sourceType as SourceType),
                  connectorStopped:
                      data.connectorRunState?.stoppedSourceTypes.includes(data.source.sourceType) ??
                      false,
                  startsOnDemand: data.connectorRunState?.startsOnDemand ?? false,
                  createdAt: data.source.createdAt,
                  hasSyncChoices: hasSyncChoices(data.source.sourceType),
              })
            : undefined,
    )

    async function syncNow(mode: 'incremental' | 'full' = 'incremental') {
        if (!data.source) return
        syncing = true
        try {
            const response = await fetch(`/api/sources/${data.source.id}/sync`, {
                method: 'POST',
                headers: { 'content-type': 'application/json' },
                body: JSON.stringify({ sync_mode: mode }),
            })
            if (!response.ok) {
                const body = (await response.json().catch(() => null)) as {
                    message?: string
                } | null
                throw new Error(body?.message ?? "Couldn't start the sync")
            }
            toast.success('Sync started')
            await invalidateAll()
        } catch (error) {
            toast.error(error instanceof Error ? error.message : "Couldn't start the sync")
        } finally {
            syncing = false
        }
    }

    async function deleteSource() {
        if (!data.source) return
        const response = await fetch(`/api/sources/${data.source.id}`, { method: 'DELETE' })
        if (!response.ok) {
            const body = (await response.json().catch(() => null)) as { message?: string } | null
            throw new Error(body?.message ?? "Couldn't delete the source")
        }
        toast.success(`${data.source.name} deleted`)
        await goto('/admin/settings/integrations', { invalidateAll: true })
    }
</script>

{#if data.source}
    <PageContainer width="narrow">
        <PageHeader
            title={data.source.name}
            description={headerState?.meta}
            backHref="/admin/settings/integrations"
            backLabel="Sources">
            {#snippet status()}
                {#if headerState?.badge}
                    <StatusBadge
                        tone={headerState.badge.tone}
                        label={headerState.badge.label}
                        spinning={headerState.badge.spinning}
                        tooltip={headerState.badge.tooltip} />
                {/if}
            {/snippet}
            {#snippet icon()}
                {#if iconPath}
                    <SourceLogo src={iconPath} size={6} />
                {:else}
                    <FallbackIcon class="text-muted-foreground size-6" aria-hidden="true" />
                {/if}
            {/snippet}
            {#snippet actions()}
                {#if !isSyncDisabled && data.source?.isActive && !headerState?.connectorWait}
                    <Button variant="outline" loading={syncing} onclick={() => syncNow()}
                        >Sync now</Button>
                    <DropdownMenu.Root>
                        <DropdownMenu.Trigger>
                            {#snippet child({ props })}
                                <Button
                                    {...props}
                                    variant="ghost"
                                    size="icon"
                                    aria-label="More actions">
                                    <MoreHorizontal />
                                </Button>
                            {/snippet}
                        </DropdownMenu.Trigger>
                        <DropdownMenu.Content align="end">
                            <DropdownMenu.Item onSelect={() => syncNow('full')}>
                                Run full sync
                            </DropdownMenu.Item>
                        </DropdownMenu.Content>
                    </DropdownMenu.Root>
                {/if}
            {/snippet}
        </PageHeader>

        <div class="space-y-10">
            {#if headerState?.connectorWait === 'not_running'}
                {#if data.connector && data.connectorDeployment && needsEnabling(data.connector, data.connectorDeployment)}
                    <Section title={`${data.connector.name} isn't enabled on this server`}>
                        <ConnectorEnableHelp
                            connectorId={data.connector.id}
                            deployment={data.connectorDeployment}
                            isAdmin />
                    </Section>
                {:else}
                    <InlineAlert
                        tone="warning"
                        title="The connector for this source isn't running"
                        description="This source syncs once the connector starts. An admin can enable it in the deployment.">
                        {#snippet link()}
                            <a
                                href={ENABLE_CONNECTORS_DOCS_URL}
                                target="_blank"
                                rel="noopener noreferrer"
                                class="underline underline-offset-4">How to enable connectors</a>
                        {/snippet}
                    </InlineAlert>
                {/if}
            {/if}
            {#if headerState?.canStart}
                <InlineAlert
                    tone="warning"
                    title="Syncing is paused"
                    description={hasSyncChoices(data.source.sourceType)
                        ? 'Choose what to sync, save it, then start.'
                        : 'This source has not synced yet.'}>
                    {#snippet action()}
                        {#if data.source}
                            <StartSourceButton sourceId={data.source.id} />
                        {/if}
                    {/snippet}
                </InlineAlert>
            {/if}
            {#if !isSyncDisabled && data.health === 'unhealthy'}
                <InlineAlert
                    tone="danger"
                    title={`Couldn't sync ${data.source.name}`}
                    description="Scheduled syncs are paused after repeated failures. Fix the cause, then sync again."
                    details={latestFailedRun?.errorMessage ?? undefined} />
            {/if}

            <!-- The Tools section shows this itself when the app is only needed to sign in. -->
            {#if !data.tools?.signIn}
                <OAuthAppPrompt status={data.oauthApp} isAdmin />
            {/if}

            {@render children()}

            {#snippet writeSetting()}
                {#if data.source}
                    <SourceWriteToolsCard
                        sourceId={data.source.id}
                        allowWriteTools={(data.source.config as Record<string, unknown>)
                            .read_only === false} />
                {/if}
            {/snippet}
            {#if data.tools}
                <ToolsSection
                    tools={data.tools}
                    oauthApp={data.oauthApp}
                    returnTo={page.url.pathname}
                    ownOAuthApp={data.ownOAuthApp}
                    writeSetting={data.hasWriteTools ? writeSetting : undefined} />
            {:else if data.hasWriteTools}
                <!-- The tools could not be listed, but the setting must stay reachable. -->
                <Section title="Tools">
                    <SettingRows>{@render writeSetting()}</SettingRows>
                </Section>
            {/if}

            {#if !isSyncDisabled}
                <Section title="Schedule">
                    <SourceSyncIntervalSetting
                        sourceId={data.source.id}
                        syncIntervalSeconds={data.source.syncIntervalSeconds} />
                </Section>

                <Section title="Sync history" description="The latest 10 sync runs.">
                    <SyncRunHistory runs={data.syncRuns} />
                </Section>
            {/if}

            <Section title="Danger zone">
                <SettingRows>
                    <SettingRow
                        label="Delete source"
                        description={isSyncDisabled
                            ? 'Removes this source and its credentials. It does not sync or index data.'
                            : 'Removes all indexed data, credentials and sync history for this source.'}>
                        <Button
                            variant="outline"
                            class="text-danger-foreground"
                            onclick={() => (showRemoveDialog = true)}>Delete source</Button>
                    </SettingRow>
                </SettingRows>
            </Section>
        </div>
    </PageContainer>

    <ConfirmDialog
        bind:open={showRemoveDialog}
        title={`Delete source "${data.source.name}"?`}
        description="This removes all indexed documents, credentials and sync history, and stops syncing. This cannot be undone."
        confirmLabel="Delete source"
        destructive
        typeToConfirm={data.source.name}
        errorTitle={`Couldn't delete ${data.source.name}`}
        onConfirm={deleteSource} />
{:else}
    {@render children()}
{/if}
