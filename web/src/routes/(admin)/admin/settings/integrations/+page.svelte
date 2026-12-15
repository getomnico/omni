<script lang="ts">
    import { Cloud, Globe, HardDrive, KeyRound, Mail, Plug, Plus, RefreshCw } from '@lucide/svelte'
    import type { Component } from 'svelte'
    import {
        CopyField,
        DataTable,
        EmptyState,
        List,
        ListRow,
        PageContainer,
        PageHeader,
        Section,
        SettingsTabs,
        SourceLogo,
        StatusBadge,
        type DataTableColumn,
        type SettingsTab,
    } from '$lib/components/app'
    import { Button } from '$lib/components/ui/button'
    import * as Tooltip from '$lib/components/ui/tooltip'
    import type { PageProps } from './$types'
    import googleLogo from '$lib/images/icons/google.svg'
    import googleAdsLogo from '$lib/images/icons/google-ads.svg'
    import darwinboxLogo from '$lib/images/icons/darwinbox.jpg'
    import slackLogo from '$lib/images/icons/slack.svg'
    import atlassianLogo from '$lib/images/icons/atlassian.svg'
    import hubspotLogo from '$lib/images/icons/hubspot.svg'
    import salesforceLogo from '$lib/images/icons/salesforce.svg'
    import snowflakeLogo from '$lib/images/icons/snowflake.svg'
    import zendeskLogo from '$lib/images/icons/zendesk.svg'
    import firefliesLogo from '$lib/images/icons/fireflies.svg'
    import microsoftLogo from '$lib/images/icons/microsoft.svg'
    import clickupLogo from '$lib/images/icons/clickup.svg'
    import notionLogo from '$lib/images/icons/notion.svg'
    import linearLogo from '$lib/images/icons/linear.svg'
    import githubLogo from '$lib/images/icons/github.svg'
    import windshiftLogo from '$lib/images/icons/windshift.png'
    import nextcloudLogo from '$lib/images/icons/nextcloud.svg'
    import paperlessLogo from '$lib/images/icons/paperless.svg'
    import imapLogo from '$lib/images/icons/imap.svg'
    import { getSourceIconPath } from '$lib/utils/icons'
    import { isSyncDisabledSource } from '$lib/utils/sources'
    import { toast } from 'svelte-sonner'
    import GoogleWorkspaceSetup from '$lib/components/google-workspace-setup.svelte'
    import McpTabContent from '$lib/components/mcp-tab-content.svelte'
    import GoogleAdsConnectorSetup from '$lib/components/google-ads-connector-setup.svelte'
    import AtlassianConnectorSetup from '$lib/components/atlassian-connector-setup.svelte'
    import SlackConnectorSetup from '$lib/components/slack-connector-setup.svelte'
    import HubspotConnectorSetup from '$lib/components/hubspot-connector-setup.svelte'
    import SalesforceConnectorSetup from '$lib/components/salesforce-connector-setup.svelte'
    import SnowflakeConnectorSetup from '$lib/components/snowflake-connector-setup.svelte'
    import FirefliesConnectorSetup from '$lib/components/fireflies-connector-setup.svelte'
    import ImapConnectorSetup from '$lib/components/imap-connector-setup.svelte'
    import MicrosoftConnectorSetup from '$lib/components/microsoft-connector-setup.svelte'
    import WebConnectorSetupDialog from '$lib/components/web-connector-setup-dialog.svelte'
    import FilesystemConnectorSetupDialog from '$lib/components/filesystem-connector-setup-dialog.svelte'
    import ClickupConnectorSetup from '$lib/components/clickup-connector-setup.svelte'
    import NotionConnectorSetup from '$lib/components/notion-connector-setup.svelte'
    import LinearConnectorSetup from '$lib/components/linear-connector-setup.svelte'
    import GithubConnectorSetup from '$lib/components/github-connector-setup.svelte'
    import PaperlessConnectorSetup from '$lib/components/paperless-connector-setup.svelte'
    import ZendeskConnectorSetup from '$lib/components/zendesk-connector-setup.svelte'
    import NextcloudConnectorSetup from '$lib/components/nextcloud-connector-setup.svelte'
    import DarwinboxConnectorSetup from '$lib/components/darwinbox-connector-setup.svelte'
    import WindshiftServerSetup from '$lib/components/windshift-server-setup.svelte'
    import type { ConnectorSetupInfo as ConnectorCard } from '$lib/connector-setup'
    import OAuthClientConfigDialog from '$lib/components/oauth-integrations/oauth-client-config-dialog.svelte'
    import { SourceType } from '$lib/types'
    import { formatDate, getSourceNoun } from '$lib/utils/sources'
    import { sourceRowState } from '$lib/utils/source-status'
    import { invalidateAll } from '$app/navigation'
    import { page } from '$app/state'
    import { onMount, onDestroy } from 'svelte'
    import { SvelteMap } from 'svelte/reactivity'
    import type { SyncRun } from '$lib/server/db/schema'

    let { data }: PageProps = $props()

    type SourceId = string
    type SyncStatusPayload = {
        overall?: {
            latestSyncRuns?: SyncRun[]
            documentCounts?: Record<SourceId, number>
        }
    }

    type OAuthProvider = {
        provider: string
        displayName: string
        configured: boolean
        updatedAt: Date | string | null
        config: Record<string, unknown>
        registrationRequiresInitialAccessToken: boolean
    }

    let mcpAddOpen = $state(false)
    let latestSyncRuns = $state<Map<SourceId, SyncRun>>(data.latestSyncRuns)
    let sourceHealth = $state<Map<SourceId, 'healthy' | 'unhealthy'>>(data.sourceHealth)
    let documentCounts = $state<Record<SourceId, number>>({})
    let eventSource = $state<EventSource | null>(null)
    const activeTab = $derived.by(() => {
        const tab = page.url.searchParams.get('tab')
        return tab === 'oauth' || tab === 'mcp' ? tab : 'sources'
    })
    const sourceTabs: SettingsTab[] = $derived([
        { label: 'Sources', href: '/admin/settings/integrations', active: activeTab === 'sources' },
        {
            label: 'OAuth apps',
            href: '/admin/settings/integrations?tab=oauth',
            active: activeTab === 'oauth',
        },
        {
            label: 'MCP servers',
            href: '/admin/settings/integrations?tab=mcp',
            active: activeTab === 'mcp',
        },
    ])

    const oauthColumns: DataTableColumn[] = [
        { key: 'app', label: 'App' },
        { key: 'clientId', label: 'Client ID' },
        { key: 'updated', label: 'Updated' },
    ]
    const halfway = $derived(Math.ceil(data.connectorCards.length / 2))
    const availableColumns = $derived([
        data.connectorCards.slice(0, halfway),
        data.connectorCards.slice(halfway),
    ])
    let activeOAuthProvider = $state<OAuthProvider | null>(null)
    const googleAdsOAuthConfigured = $derived(
        data.oauthProviders.some(
            (provider) => provider.provider === 'google_ads' && provider.configured,
        ),
    )

    $effect(() => {
        latestSyncRuns = data.latestSyncRuns
        sourceHealth = data.sourceHealth
    })

    onMount(() => {
        // Set up Server-Sent Events for real-time sync status updates
        eventSource = new EventSource('/api/indexing/status?scope=org')
        eventSource.onmessage = (event) => {
            try {
                const statusData = JSON.parse(event.data) as SyncStatusPayload
                if (statusData.overall?.latestSyncRuns) {
                    const updated = new SvelteMap(latestSyncRuns)
                    for (const sync of statusData.overall.latestSyncRuns) {
                        updated.set(sync.sourceId, sync)
                    }
                    latestSyncRuns = updated
                }
                if (statusData.overall?.documentCounts) {
                    documentCounts = statusData.overall.documentCounts
                }
            } catch (error) {
                console.error('Error parsing SSE data:', error)
            }
        }

        eventSource.onerror = (error) => {
            console.error('EventSource error:', error)
        }
    })

    onDestroy(() => {
        if (eventSource) {
            eventSource.close()
        }
    })

    type SyncMode = 'incremental' | 'full'

    async function handleSync(sourceId: string, mode: SyncMode = 'incremental') {
        try {
            const response = await fetch(`/api/sources/${sourceId}/sync`, {
                method: 'POST',
                headers: {
                    'content-type': 'application/json',
                },
                body: JSON.stringify({ sync_mode: mode }),
            })
            if (!response.ok) {
                const body = await response.json().catch(() => null)
                toast.error(body?.message || 'Failed to trigger sync')
            } else {
                toast.success(
                    `${mode === 'full' ? 'Full sync' : 'Incremental sync'} triggered successfully`,
                )
                await invalidateAll()
            }
        } catch (error) {
            console.error('Error triggering sync:', error)
            toast.error('Failed to trigger sync')
        }
    }

    let activeSetup = $state<string | null>(null)

    function setUpOrg(card: ConnectorCard) {
        activeSetup = card.id
    }

    function scopesForProvider(provider: string): string[] {
        return (
            data.connectorCards.find((card) => card.oauthProvider === provider)?.oauthScopes ?? []
        )
    }

    function usesDomainWideDelegation(sourceType: string): boolean {
        return (
            sourceType === SourceType.GOOGLE_DRIVE ||
            sourceType === SourceType.GMAIL ||
            sourceType === SourceType.GOOGLE_CHAT
        )
    }

    function handleSetupSuccess() {
        activeSetup = null
        window.location.reload()
    }

    function closeSetup() {
        activeSetup = null
    }

    function closeOAuthDialog() {
        activeOAuthProvider = null
    }

    const integrationIcons: Record<string, string> = {
        google: googleLogo,
        google_ads: googleAdsLogo,
        darwinbox: darwinboxLogo,
        slack: slackLogo,
        atlassian: atlassianLogo,
        hubspot: hubspotLogo,
        salesforce: salesforceLogo,
        snowflake: snowflakeLogo,
        zendesk: zendeskLogo,
        fireflies: firefliesLogo,
        microsoft: microsoftLogo,
        clickup: clickupLogo,
        notion: notionLogo,
        linear: linearLogo,
        github: githubLogo,
        nextcloud: nextcloudLogo,
        paperless_ngx: paperlessLogo,
        imap: imapLogo,
    }

    const oauthProviderIcons: Record<string, string> = {
        atlassian: atlassianLogo,
        clickup: clickupLogo,
        fireflies: firefliesLogo,
        github: githubLogo,
        google: googleLogo,
        google_ads: googleAdsLogo,
        hubspot: hubspotLogo,
        linear: linearLogo,
        microsoft: microsoftLogo,
        nextcloud: nextcloudLogo,
        notion: notionLogo,
        darwinbox: darwinboxLogo,
        slack: slackLogo,
    }

    const connectorFallbackIcons: Record<string, typeof Plug> = {
        web: Globe,
        filesystem: HardDrive,
        imap: Mail,
        paperless_ngx: HardDrive,
        nextcloud: Cloud,
    }

    function getIntegrationIcon(integrationId: string): string | null {
        return integrationIcons[integrationId] ?? null
    }

    function normalizeStatus(status: string | null | undefined) {
        return status?.toLowerCase()
    }
    const sourceTypeSlug: Record<string, string> = {
        [SourceType.GOOGLE_DRIVE]: 'drive',
        [SourceType.GMAIL]: 'gmail',
        [SourceType.LOCAL_FILES]: 'filesystem',
        [SourceType.ONE_DRIVE]: 'microsoft',
        [SourceType.OUTLOOK]: 'microsoft',
        [SourceType.OUTLOOK_CALENDAR]: 'microsoft',
        [SourceType.SHARE_POINT]: 'microsoft',
        [SourceType.MS_TEAMS]: 'microsoft',
    }

    function getConfigureUrl(sourceType: SourceType, sourceId: string): string {
        const slug = sourceTypeSlug[sourceType] ?? sourceType
        return `/admin/settings/integrations/${slug}/${sourceId}`
    }
</script>

<svelte:head>
    <title>Sources - Settings</title>
</svelte:head>

{#snippet connectorLogo(iconPath: string | null, FallbackIcon: Component<{ class?: string }>)}
    {#if iconPath}
        <SourceLogo src={iconPath} size={5} />
    {:else}
        <FallbackIcon class="text-muted-foreground size-5" />
    {/if}
{/snippet}

<PageContainer width="wide">
    <PageHeader title="Sources" description="Apps connected for everyone in your organization.">
        {#snippet actions()}
            {#if activeTab === 'sources'}
                <Button href="#available-sources"><Plus />Add source</Button>
            {:else if activeTab === 'mcp'}
                <Button onclick={() => (mcpAddOpen = true)}><Plus />Add MCP server</Button>
            {/if}
        {/snippet}
        {#snippet tabs()}
            <SettingsTabs tabs={sourceTabs} label="Sources sections" />
        {/snippet}
    </PageHeader>

    {#if activeTab === 'sources'}
        <div class="space-y-10">
            <Section title="Connected sources">
                {#if data.connectedSources.length > 0}
                    <List label="Connected sources">
                        {#each data.connectedSources as source (source.id)}
                            {@const isSyncDisabled = isSyncDisabledSource(source)}
                            {@const isPushed = data.pushSourceIds.includes(source.id)}
                            {@const noun = getSourceNoun(source.sourceType as SourceType)}
                            {@const sync = latestSyncRuns.get(source.id) ?? null}
                            {@const state = sourceRowState({
                                isActive: source.isActive,
                                isRevoked: isPushed && !source.isActive,
                                syncDisabled: isSyncDisabled,
                                health: sourceHealth.get(source.id),
                                sync,
                                documentCount: documentCounts[source.id],
                                noun,
                            })}
                            {@const canConfigure =
                                !isPushed &&
                                (data.googleDwdEnabled ||
                                    !usesDomainWideDelegation(source.sourceType))}
                            {@const canSync = source.isActive && !isSyncDisabled && !isPushed}
                            <ListRow
                                title={source.name}
                                meta={state.meta}
                                muted={state.muted}
                                href={canConfigure
                                    ? getConfigureUrl(source.sourceType as SourceType, source.id)
                                    : undefined}>
                                {#snippet icon()}
                                    {@render connectorLogo(
                                        getSourceIconPath(source.sourceType as SourceType),
                                        connectorFallbackIcons[source.sourceType] ?? Plug,
                                    )}
                                {/snippet}
                                {#snippet status()}
                                    {#if state.badge}
                                        <StatusBadge
                                            tone={state.badge.tone}
                                            label={state.badge.label}
                                            tooltip={state.badge.tooltip}
                                            spinning={state.badge.spinning} />
                                    {/if}
                                {/snippet}
                                {#snippet trailing()}
                                    {#if canSync}
                                        <Tooltip.Provider>
                                            <Tooltip.Root>
                                                <Tooltip.Trigger>
                                                    {#snippet child({ props })}
                                                        <Button
                                                            {...props}
                                                            variant="ghost"
                                                            size="icon-sm"
                                                            aria-label={`Sync ${source.name} now`}
                                                            disabled={normalizeStatus(
                                                                sync?.status,
                                                            ) === 'running'}
                                                            onclick={() => handleSync(source.id)}>
                                                            <RefreshCw />
                                                        </Button>
                                                    {/snippet}
                                                </Tooltip.Trigger>
                                                <Tooltip.Content>Sync now</Tooltip.Content>
                                            </Tooltip.Root>
                                        </Tooltip.Provider>
                                    {/if}
                                {/snippet}
                            </ListRow>
                        {/each}
                    </List>
                {:else}
                    <div class="border-border border-y">
                        <EmptyState
                            size="inline"
                            title="No sources connected yet"
                            description="Add an app below and Omni starts indexing it for everyone in your organization." />
                    </div>
                {/if}
            </Section>

            {#if data.windshiftRegistered}
                <Section
                    title="Windshift server"
                    description="Windshift is a personal source: people connect it from Connections. Set the server URL here.">
                    <List label="Windshift server">
                        <ListRow
                            title="Windshift"
                            meta={data.windshiftConfig.base_url ??
                                data.windshiftEffectiveBaseUrl ??
                                'Not configured'}>
                            {#snippet icon()}
                                <SourceLogo src={windshiftLogo} size={5} />
                            {/snippet}
                            {#snippet trailing()}
                                <Button
                                    variant="outline"
                                    size="sm"
                                    aria-label={data.windshiftConfig.base_url
                                        ? 'Edit Windshift server'
                                        : 'Set up Windshift server'}
                                    onclick={() => (activeSetup = 'windshift')}>
                                    {data.windshiftConfig.base_url ? 'Edit' : 'Set up'}
                                </Button>
                            {/snippet}
                        </ListRow>
                    </List>
                </Section>
            {/if}

            <Section
                id="available-sources"
                title="Available sources"
                description="Add an app once to make it available to everyone.">
                <div class="grid items-start gap-x-8 lg:grid-cols-2">
                    {#each availableColumns as column, index (index)}
                        <List label={`Available sources, part ${index + 1}`}>
                            {#each column as card (card.id)}
                                <ListRow title={card.name} meta={card.description}>
                                    {#snippet icon()}
                                        {@render connectorLogo(
                                            getIntegrationIcon(card.id),
                                            connectorFallbackIcons[card.id] ?? Plug,
                                        )}
                                    {/snippet}
                                    {#snippet trailing()}
                                        <Button
                                            variant="outline"
                                            size="sm"
                                            aria-label={`Add ${card.name}`}
                                            disabled={!card.org.available}
                                            title={card.org.available ? undefined : card.org.reason}
                                            onclick={() => setUpOrg(card)}>Add</Button>
                                    {/snippet}
                                </ListRow>
                            {/each}
                        </List>
                    {/each}
                </div>
            </Section>
        </div>
    {:else if activeTab === 'oauth'}
        <div class="space-y-10">
            <Section
                title="OAuth apps"
                description="Client credentials that let people connect their own accounts.">
                <DataTable
                    columns={oauthColumns}
                    rows={data.oauthProviders}
                    rowKey={(provider) => provider.provider}
                    label="OAuth apps"
                    rowLabel={(provider) => `Edit ${provider.displayName}`}
                    onRowClick={(provider) => (activeOAuthProvider = provider)}>
                    {#snippet cell(provider, column)}
                        {#if column.key === 'app'}
                            <span class="flex items-center gap-3">
                                {@render connectorLogo(
                                    oauthProviderIcons[provider.provider.split(':')[0]] ?? null,
                                    KeyRound,
                                )}
                                <span class="font-medium">{provider.displayName}</span>
                                {#if !provider.configured}
                                    <StatusBadge tone="neutral" label="Not set up" />
                                {/if}
                            </span>
                        {:else if column.key === 'clientId'}
                            <span class="text-muted-foreground font-mono text-xs">
                                {typeof provider.config.oauth_client_id === 'string'
                                    ? provider.config.oauth_client_id
                                    : '-'}
                            </span>
                        {:else}
                            <span class="text-muted-foreground">
                                {provider.updatedAt
                                    ? formatDate(
                                          new Date(provider.updatedAt),
                                          page.data.user?.configuration,
                                      )
                                    : '-'}
                            </span>
                        {/if}
                    {/snippet}
                    {#snippet empty()}
                        <EmptyState
                            size="inline"
                            title="No OAuth apps"
                            description="None of the installed connectors use OAuth yet." />
                    {/snippet}
                </DataTable>
            </Section>
            {#if data.oauthProviders.length > 0}
                <Section
                    id="redirect-uri"
                    title="Redirect URI"
                    description="Use this callback URL when you register an OAuth app with a provider.">
                    <CopyField value={data.oauthRedirectUri} label="redirect URI" />
                </Section>
            {/if}
        </div>
    {:else}
        <McpTabContent
            bind:addOpen={mcpAddOpen}
            sources={data.mcpTab.sources}
            manifestBySourceType={data.mcpTab.manifestBySourceType} />
    {/if}
</PageContainer>

{#if data.googleDwdEnabled}
    <GoogleWorkspaceSetup
        open={activeSetup === 'google'}
        onSuccess={handleSetupSuccess}
        onCancel={closeSetup} />
{/if}

<GoogleAdsConnectorSetup
    open={activeSetup === 'google_ads'}
    oauthConfigured={googleAdsOAuthConfigured}
    onSuccess={handleSetupSuccess}
    onCancel={closeSetup} />

<AtlassianConnectorSetup
    open={activeSetup === 'atlassian'}
    onSuccess={handleSetupSuccess}
    onCancel={closeSetup} />

<SlackConnectorSetup
    open={activeSetup === 'slack'}
    onSuccess={handleSetupSuccess}
    onCancel={closeSetup} />

<WebConnectorSetupDialog
    open={activeSetup === 'web'}
    onSuccess={handleSetupSuccess}
    onCancel={closeSetup} />

<FilesystemConnectorSetupDialog
    open={activeSetup === 'filesystem'}
    onSuccess={handleSetupSuccess}
    onCancel={closeSetup} />

<HubspotConnectorSetup
    open={activeSetup === 'hubspot'}
    onSuccess={handleSetupSuccess}
    onCancel={closeSetup} />

<SalesforceConnectorSetup
    open={activeSetup === 'salesforce'}
    onSuccess={handleSetupSuccess}
    onCancel={closeSetup} />

<SnowflakeConnectorSetup
    open={activeSetup === 'snowflake'}
    onSuccess={handleSetupSuccess}
    onCancel={closeSetup} />

<FirefliesConnectorSetup
    open={activeSetup === 'fireflies'}
    onSuccess={handleSetupSuccess}
    onCancel={closeSetup} />

<ImapConnectorSetup
    open={activeSetup === 'imap'}
    onSuccess={handleSetupSuccess}
    onCancel={closeSetup} />

<MicrosoftConnectorSetup
    open={activeSetup === 'microsoft'}
    oauthRedirectUri={data.oauthRedirectUri}
    onSuccess={handleSetupSuccess}
    onCancel={closeSetup} />

<ClickupConnectorSetup
    open={activeSetup === 'clickup'}
    onSuccess={handleSetupSuccess}
    onCancel={closeSetup} />

<NotionConnectorSetup
    open={activeSetup === 'notion'}
    onSuccess={handleSetupSuccess}
    onCancel={closeSetup} />

<LinearConnectorSetup
    open={activeSetup === 'linear'}
    onSuccess={handleSetupSuccess}
    onCancel={closeSetup} />

<GithubConnectorSetup
    open={activeSetup === 'github'}
    onSuccess={handleSetupSuccess}
    onCancel={closeSetup} />

<PaperlessConnectorSetup
    open={activeSetup === 'paperless_ngx'}
    onSuccess={handleSetupSuccess}
    onCancel={closeSetup} />

<NextcloudConnectorSetup
    open={activeSetup === 'nextcloud'}
    onSuccess={handleSetupSuccess}
    onCancel={closeSetup} />

<ZendeskConnectorSetup
    open={activeSetup === 'zendesk'}
    onSuccess={handleSetupSuccess}
    onCancel={closeSetup} />

<DarwinboxConnectorSetup
    open={activeSetup === 'darwinbox'}
    onSuccess={handleSetupSuccess}
    onCancel={closeSetup} />

<WindshiftServerSetup
    open={activeSetup === 'windshift'}
    baseUrl={data.windshiftConfig.base_url ?? ''}
    onSuccess={handleSetupSuccess}
    onCancel={closeSetup} />

{#if activeOAuthProvider}
    <OAuthClientConfigDialog
        open={activeOAuthProvider !== null}
        provider={activeOAuthProvider.provider}
        displayName={activeOAuthProvider.displayName}
        configured={activeOAuthProvider.configured}
        registrationRequiresInitialAccessToken={activeOAuthProvider.registrationRequiresInitialAccessToken}
        config={activeOAuthProvider.config}
        redirectUri={data.oauthRedirectUri}
        scopes={scopesForProvider(activeOAuthProvider.provider)}
        onSaved={closeOAuthDialog}
        onCancel={closeOAuthDialog} />
{/if}
