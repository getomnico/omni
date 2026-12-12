<script lang="ts">
    import {
        Card,
        CardContent,
        CardDescription,
        CardHeader,
        CardTitle,
        CardFooter,
    } from '$lib/components/ui/card'
    import { Button } from '$lib/components/ui/button'
    import * as ButtonGroup from '$lib/components/ui/button-group/index.js'
    import * as DropdownMenu from '$lib/components/ui/dropdown-menu/index.js'
    import * as Popover from '$lib/components/ui/popover'
    import * as Alert from '$lib/components/ui/alert'
    import * as Tabs from '$lib/components/ui/tabs'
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
    import { copyTextToClipboard } from '$lib/utils'
    import { getSourceIconPath } from '$lib/utils/icons'
    import { isSyncDisabledSource } from '$lib/utils/sources'
    import {
        AlertTriangle,
        Check,
        ChevronDown,
        Cloud,
        Copy,
        Globe,
        HardDrive,
        KeyRound,
        Mail,
    } from '@lucide/svelte'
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
    import ConnectorSetupFlow, { type FlowStep } from '$lib/components/connector-setup-flow.svelte'
    import RemoveSourceDialog from './remove-source-dialog.svelte'
    import type { ConnectorCard, SetupMode } from '$lib/connector-setup'
    import OAuthClientConfigDialog from '$lib/components/oauth-integrations/oauth-client-config-dialog.svelte'
    import { Badge } from '$lib/components/ui/badge'
    import { SourceType } from '$lib/types'
    import { formatDate, getSourceNoun, getStatusColor } from '$lib/utils/sources'
    import { goto, invalidateAll } from '$app/navigation'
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

    let latestSyncRuns = $state<Map<SourceId, SyncRun>>(data.latestSyncRuns)
    let sourceHealth = $state<Map<SourceId, 'healthy' | 'unhealthy'>>(data.sourceHealth)
    let documentCounts = $state<Record<SourceId, number>>({})
    let eventSource = $state<EventSource | null>(null)
    let activeTab = $state(
        page.url.searchParams.get('tab') === 'oauth'
            ? 'oauth'
            : page.url.searchParams.get('tab') === 'mcp'
              ? 'mcp'
              : 'sources',
    )
    let activeOAuthProvider = $state<OAuthProvider | null>(null)
    let redirectUriCopied = $state(false)
    const googleAdsOAuthConfigured = $derived(
        data.oauthProviders.some(
            (provider) => provider.provider === 'google_ads' && provider.configured,
        ),
    )
    let copyResetTimer: ReturnType<typeof setTimeout> | null = null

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

    let flowCardId = $state<string | null>(null)
    let flowStep = $state<FlowStep | null>(null)
    let removeTarget = $state<{ id: string; name: string } | null>(null)
    const flowCard = $derived(data.connectorCards.find((card) => card.id === flowCardId) ?? null)

    function cardIsSetUp(card: ConnectorCard): boolean {
        return card.orgSources.length > 0 || (card.individual.available && card.oauthConfigured)
    }

    function startFlow(card: ConnectorCard) {
        flowCardId = card.id
        if (cardIsSetUp(card)) {
            flowStep = 'manage'
        } else if (card.org.available && card.individual.available) {
            flowStep = 'choose'
        } else if (card.individual.available) {
            continueSetup(card, 'individual')
        } else {
            continueSetup(card, 'org')
        }
    }

    function continueSetup(card: ConnectorCard, mode: SetupMode) {
        flowCardId = card.id
        if (mode === 'org') {
            closeFlow()
            activeSetup = card.id
        } else if (card.oauthConfigured) {
            flowStep = 'ready'
        } else {
            editOAuthApp(card)
        }
    }

    function editOAuthApp(card: ConnectorCard) {
        activeOAuthProvider =
            data.oauthProviders.find((provider) => provider.provider === card.oauthProvider) ?? null
        flowStep = null
    }

    function closeFlow() {
        flowCardId = null
        flowStep = null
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

    function handleOAuthAppSaved() {
        activeOAuthProvider = null
        if (flowCardId) flowStep = 'ready'
    }

    function handleOAuthAppCancel() {
        activeOAuthProvider = null
        closeFlow()
    }

    async function copyRedirectUri() {
        try {
            await copyTextToClipboard(data.oauthRedirectUri)
            redirectUriCopied = true
            toast.success('Redirect URI copied')
            if (copyResetTimer) clearTimeout(copyResetTimer)
            copyResetTimer = setTimeout(() => {
                redirectUriCopied = false
                copyResetTimer = null
            }, 2000)
        } catch {
            toast.error('Failed to copy redirect URI')
        }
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

<div class="h-full overflow-y-auto p-6 py-8 pb-24">
    <div class="mx-auto max-w-screen-lg space-y-8">
        <!-- Page Header -->
        <div>
            <h1 class="text-3xl font-bold tracking-tight">Sources</h1>
            <p class="text-muted-foreground mt-2">
                Manage organization-level data source connections
            </p>
        </div>

        <Tabs.Root bind:value={activeTab}>
            <div class="mb-6 border-b pb-2">
                <Tabs.List
                    variant="line"
                    class="w-full max-w-md gap-6 p-0"
                    aria-label="Integration settings">
                    <Tabs.Trigger
                        value="sources"
                        class="data-[state=active]:text-foreground data-[state=active]:after:bg-foreground text-muted-foreground h-11 cursor-pointer rounded-none px-1 data-[state=active]:font-semibold data-[state=active]:after:bottom-[-10px] data-[state=active]:after:opacity-100">
                        Sources
                    </Tabs.Trigger>
                    <Tabs.Trigger
                        value="oauth"
                        class="data-[state=active]:text-foreground data-[state=active]:after:bg-foreground text-muted-foreground h-11 cursor-pointer rounded-none px-1 data-[state=active]:font-semibold data-[state=active]:after:bottom-[-10px] data-[state=active]:after:opacity-100">
                        OAuth Apps
                    </Tabs.Trigger>
                    <Tabs.Trigger
                        value="mcp"
                        class="data-[state=active]:text-foreground data-[state=active]:after:bg-foreground text-muted-foreground h-11 cursor-pointer rounded-none px-1 data-[state=active]:font-semibold data-[state=active]:after:bottom-[-10px] data-[state=active]:after:opacity-100">
                        MCP
                    </Tabs.Trigger>
                </Tabs.List>
            </div>

            <Tabs.Content value="sources" class="space-y-8">
                <!-- Connected Sources Section -->
                <div class="space-y-4">
                    <div>
                        <h2 class="text-xl font-semibold">Organization Integrations</h2>
                        <p class="text-muted-foreground text-sm">
                            Org-level sources connected to Omni. Sync-enabled sources are indexed;
                            MCP-only sources expose live agent actions without indexing data.
                        </p>
                    </div>

                    {#if data.connectedSources.length > 0}
                        <div class="space-y-2">
                            {#each data.connectedSources as source (source.id)}
                                {@const isSyncDisabled = isSyncDisabledSource(source)}
                                {@const isPushed = data.pushSourceIds.includes(source.id)}
                                {@const noun = getSourceNoun(source.sourceType as SourceType)}
                                {@const sync = latestSyncRuns.get(source.id)}
                                {@const health = sourceHealth.get(source.id)}
                                {@const isSyncRunning = normalizeStatus(sync?.status) === 'running'}
                                <div
                                    class="bg-card flex items-center justify-between gap-4 rounded-lg border px-4 py-3">
                                    <div class="flex flex-1 items-start gap-3">
                                        {#if getSourceIconPath(source.sourceType as SourceType)}
                                            <img
                                                src={getSourceIconPath(
                                                    source.sourceType as SourceType,
                                                )}
                                                alt={source.name}
                                                class="h-6 w-6" />
                                        {:else if source.sourceType === 'web'}
                                            <Globe class="h-6 w-6" />
                                        {:else if source.sourceType === 'local_files'}
                                            <HardDrive class="h-6 w-6" />
                                        {:else if source.sourceType === 'imap'}
                                            <Mail class="h-6 w-6" />
                                        {:else if source.sourceType === 'paperless_ngx'}
                                            <HardDrive class="h-6 w-6" />
                                        {:else if source.sourceType === 'nextcloud'}
                                            <Cloud class="h-6 w-6" />
                                        {/if}
                                        <div class="flex flex-col gap-0.5">
                                            <div class="flex items-center gap-2">
                                                <span class="truncate overflow-hidden font-medium"
                                                    >{source.name}</span>
                                                <span
                                                    class={`inline-flex items-center rounded-full px-2 py-0.5 text-xs font-medium ${getStatusColor(source.isActive)}`}>
                                                    {source.isActive ? 'Enabled' : 'Disabled'}
                                                </span>
                                                {#if !isSyncDisabled && health === 'unhealthy'}
                                                    <span
                                                        class="inline-flex items-center gap-1 rounded-full bg-red-100 px-2 py-0.5 text-xs font-medium text-red-800 dark:bg-red-900/20 dark:text-red-400">
                                                        <AlertTriangle class="h-3 w-3" />
                                                        Unhealthy
                                                    </span>
                                                    <Popover.Root>
                                                        <Popover.Trigger
                                                            class="cursor-pointer border-0 bg-transparent p-0 text-xs font-medium text-red-600 underline-offset-2 hover:underline">
                                                            View error
                                                        </Popover.Trigger>
                                                        <Popover.Content
                                                            align="start"
                                                            class="bg-card w-96 max-w-[calc(100vw-2rem)] p-4">
                                                            <Alert.Root
                                                                class="border-0 bg-transparent p-0 text-red-900 dark:text-red-50">
                                                                <AlertTriangle class="h-4 w-4" />
                                                                <Alert.Title
                                                                    >Source unhealthy</Alert.Title>
                                                                <Alert.Description class="min-w-0">
                                                                    Scheduled syncs have been paused
                                                                    after repeated failures.
                                                                    {#if sync?.errorMessage}
                                                                        <div
                                                                            class="mt-3 max-w-full min-w-0 space-y-1">
                                                                            <div
                                                                                class="text-xs font-medium">
                                                                                Error message
                                                                            </div>
                                                                            <code
                                                                                class="block max-h-48 max-w-full overflow-auto font-mono text-xs break-all whitespace-pre-wrap">
                                                                                {sync.errorMessage}
                                                                            </code>
                                                                        </div>
                                                                    {/if}
                                                                </Alert.Description>
                                                            </Alert.Root>
                                                        </Popover.Content>
                                                    </Popover.Root>
                                                {/if}
                                            </div>
                                            {#if isSyncDisabled}
                                                <div class="text-muted-foreground text-xs">
                                                    MCP actions only · Source data is not synced
                                                </div>
                                            {:else}
                                                <div
                                                    class="text-muted-foreground flex items-center gap-1 text-xs">
                                                    {#if sync && normalizeStatus(sync.status) === 'running'}
                                                        {#if sync.documentsScanned && sync.documentsScanned > 0}
                                                            <span
                                                                >Syncing... {sync.documentsScanned.toLocaleString()}
                                                                {noun} scanned{#if sync.documentsUpdated && sync.documentsUpdated > 0},
                                                                    {sync.documentsUpdated.toLocaleString()}
                                                                    updated{/if}
                                                                {#if documentCounts[source.id]}
                                                                    ({documentCounts[
                                                                        source.id
                                                                    ].toLocaleString()} indexed, scanned
                                                                    includes duplicates across users)
                                                                {/if}</span>
                                                        {:else}
                                                            <span>Syncing...</span>
                                                        {/if}
                                                    {:else if sync && normalizeStatus(sync.status) === 'failed'}
                                                        <span
                                                            class="text-destructive"
                                                            title={sync.errorMessage}
                                                            >Last sync failed: {formatDate(
                                                                sync.completedAt ?? null,
                                                                page.data.user?.configuration,
                                                            )}</span>
                                                    {:else}
                                                        <span
                                                            >Last sync: {formatDate(
                                                                sync?.completedAt ?? null,
                                                                page.data.user?.configuration,
                                                            )}</span>
                                                    {/if}
                                                    {#if !sync || normalizeStatus(sync.status) !== 'running'}
                                                        {#if documentCounts[source.id]}
                                                            <span class="text-muted-foreground"
                                                                >·</span>
                                                            <span
                                                                >{documentCounts[
                                                                    source.id
                                                                ].toLocaleString()}
                                                                {noun} indexed</span>
                                                        {/if}
                                                    {/if}
                                                </div>
                                            {/if}
                                        </div>
                                    </div>
                                    <div class="flex gap-2">
                                        {#if source.isActive && !isSyncDisabled && !isPushed}
                                            <ButtonGroup.Root>
                                                <Button
                                                    variant="default"
                                                    size="sm"
                                                    class="cursor-pointer"
                                                    disabled={isSyncRunning}
                                                    onclick={() => handleSync(source.id)}>
                                                    Sync
                                                </Button>
                                                <DropdownMenu.Root>
                                                    <DropdownMenu.Trigger>
                                                        {#snippet child({ props })}
                                                            <Button
                                                                {...props}
                                                                variant="default"
                                                                size="sm"
                                                                class="cursor-pointer px-2"
                                                                disabled={isSyncRunning}
                                                                aria-label="Choose sync mode">
                                                                <ChevronDown class="h-4 w-4" />
                                                            </Button>
                                                        {/snippet}
                                                    </DropdownMenu.Trigger>
                                                    <DropdownMenu.Content align="end" class="w-56">
                                                        <DropdownMenu.Item
                                                            disabled={isSyncRunning}
                                                            onSelect={() =>
                                                                handleSync(
                                                                    source.id,
                                                                    'incremental',
                                                                )}
                                                            class="cursor-pointer items-start">
                                                            <Check
                                                                class="mt-0.5 h-4 w-4 text-green-600" />
                                                            <div class="flex flex-col gap-0.5">
                                                                <span>Run incremental sync</span>
                                                                <span
                                                                    class="text-muted-foreground text-xs">
                                                                    Default / recommended
                                                                </span>
                                                            </div>
                                                        </DropdownMenu.Item>
                                                        <DropdownMenu.Item
                                                            disabled={isSyncRunning}
                                                            onSelect={() =>
                                                                handleSync(source.id, 'full')}
                                                            class="cursor-pointer items-start">
                                                            <div class="h-4 w-4 shrink-0"></div>
                                                            <div class="flex flex-col gap-0.5">
                                                                <span>Run full sync</span>
                                                                <span
                                                                    class="text-muted-foreground text-xs">
                                                                    Re-scan all data
                                                                </span>
                                                            </div>
                                                        </DropdownMenu.Item>
                                                    </DropdownMenu.Content>
                                                </DropdownMenu.Root>
                                            </ButtonGroup.Root>
                                        {/if}
                                        {#if !isPushed && (data.googleDwdEnabled || !usesDomainWideDelegation(source.sourceType))}
                                            <Button
                                                variant="ghost"
                                                size="sm"
                                                class="cursor-pointer"
                                                href={getConfigureUrl(
                                                    source.sourceType as SourceType,
                                                    source.id,
                                                )}>
                                                Settings
                                            </Button>
                                        {/if}
                                    </div>
                                </div>
                            {/each}
                        </div>
                    {:else}
                        <div class="py-12 text-center">
                            <p class="text-muted-foreground text-sm">
                                No org-level integrations configured yet. Connect an integration
                                below to get started.
                            </p>
                        </div>
                    {/if}
                </div>

                <!-- Windshift server (personal OAuth source, server-level config) -->
                {#if data.windshiftRegistered}
                    <div class="space-y-4">
                        <div>
                            <h2 class="text-xl font-semibold">Windshift server</h2>
                            <p class="text-muted-foreground text-sm">
                                Windshift is a personal OAuth source: users connect it from My
                                Integrations. Configure the Windshift server URL here — no env vars
                                required.
                            </p>
                        </div>

                        <Card class="flex flex-col">
                            <CardHeader>
                                <CardTitle class="flex items-center gap-3">
                                    <div
                                        class="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl border border-slate-200/70 bg-white/95 shadow-sm">
                                        <img
                                            src={windshiftLogo}
                                            alt="Windshift"
                                            class="h-6 w-6 object-contain" />
                                    </div>
                                    Windshift
                                </CardTitle>
                                <CardDescription>
                                    Base URL of the Windshift instance Omni talks to. OAuth client
                                    registration is automatic (DCR + PKCE); there is no client
                                    secret to configure.
                                </CardDescription>
                            </CardHeader>
                            <CardContent class="flex-1 space-y-2">
                                {#if data.windshiftConfig.base_url}
                                    <div class="text-sm">
                                        <span class="text-muted-foreground">Windshift URL:</span>
                                        <code
                                            class="bg-muted ml-2 rounded px-1.5 py-0.5 text-xs break-all">
                                            {data.windshiftConfig.base_url}
                                        </code>
                                    </div>
                                {:else if data.windshiftEffectiveBaseUrl}
                                    <div class="text-sm">
                                        <span class="text-muted-foreground"
                                            >Serving via env fallback:</span>
                                        <code
                                            class="bg-muted ml-2 rounded px-1.5 py-0.5 text-xs break-all">
                                            {data.windshiftEffectiveBaseUrl}
                                        </code>
                                    </div>
                                {:else}
                                    <Badge variant="outline">Not configured</Badge>
                                {/if}
                            </CardContent>
                            <CardFooter>
                                <Button
                                    size="sm"
                                    variant={data.windshiftConfig.base_url ? 'outline' : 'default'}
                                    class="cursor-pointer"
                                    onclick={() => (activeSetup = 'windshift')}>
                                    {data.windshiftConfig.base_url ? 'Edit' : 'Configure'}
                                </Button>
                            </CardFooter>
                        </Card>
                    </div>
                {/if}

                <!-- Connectors -->
                <div class="space-y-4">
                    <div>
                        <h2 class="text-xl font-semibold">Connectors</h2>
                        <p class="text-muted-foreground text-sm">
                            Choose how people connect each app: everyone signs in with their own
                            account, one connection for the organization, or both.
                        </p>
                    </div>

                    <div class="grid gap-6 md:grid-cols-2 lg:grid-cols-3">
                        {#each data.connectorCards as card (card.id)}
                            {@const setUp = cardIsSetUp(card)}
                            <Card class="flex flex-col">
                                <CardHeader>
                                    <CardTitle class="flex items-center gap-3">
                                        {#if getIntegrationIcon(card.id)}
                                            <div
                                                class="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl border border-slate-200/70 bg-white/95 shadow-sm">
                                                <img
                                                    src={getIntegrationIcon(card.id)}
                                                    alt={card.name}
                                                    class="h-6 w-6 object-contain" />
                                            </div>
                                        {:else if card.id === 'web'}
                                            <div
                                                class="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl border border-slate-200/70 bg-white/95 shadow-sm">
                                                <Globe class="h-6 w-6 text-slate-700" />
                                            </div>
                                        {:else if card.id === 'filesystem'}
                                            <div
                                                class="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl border border-slate-200/70 bg-white/95 shadow-sm">
                                                <HardDrive class="h-6 w-6 text-slate-700" />
                                            </div>
                                        {:else if card.id === 'imap'}
                                            <div
                                                class="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl border border-slate-200/70 bg-white/95 shadow-sm">
                                                <Mail class="h-6 w-6 text-slate-700" />
                                            </div>
                                        {:else if card.id === 'paperless_ngx'}
                                            <div
                                                class="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl border border-slate-200/70 bg-white/95 shadow-sm">
                                                <HardDrive class="h-6 w-6 text-slate-700" />
                                            </div>
                                        {:else if card.id === 'nextcloud'}
                                            <div
                                                class="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl border border-slate-200/70 bg-white/95 shadow-sm">
                                                <Cloud class="h-6 w-6 text-slate-700" />
                                            </div>
                                        {/if}
                                        <span>{card.name}</span>
                                    </CardTitle>
                                    <CardDescription>{card.description}</CardDescription>
                                </CardHeader>
                                <CardContent class="flex-1 text-sm">
                                    {#if setUp}
                                        <div class="flex flex-wrap items-center gap-2">
                                            {#if card.orgSources.length > 0}
                                                <Badge variant="secondary">Organization</Badge>
                                            {/if}
                                            {#if card.individual.available && card.oauthConfigured}
                                                <Badge variant="secondary">
                                                    Individual ({card.individualConnections})
                                                </Badge>
                                            {/if}
                                        </div>
                                    {:else}
                                        <span class="text-muted-foreground">Not set up</span>
                                    {/if}
                                </CardContent>
                                <CardFooter class="flex gap-2">
                                    <Button
                                        size="sm"
                                        variant={setUp ? 'outline' : 'default'}
                                        class="cursor-pointer"
                                        onclick={() => startFlow(card)}>
                                        {setUp ? 'Manage' : 'Set up'}
                                    </Button>
                                </CardFooter>
                            </Card>
                        {/each}
                    </div>
                </div>
            </Tabs.Content>

            <Tabs.Content value="oauth" class="space-y-6">
                <div>
                    <h2 class="text-xl font-semibold">OAuth app clients</h2>
                    <p class="text-muted-foreground text-sm">
                        Configure OAuth clients for your connected apps. These clients are used when
                        users set up their own connections, or when users invoke API calls to
                        connected apps.
                    </p>
                </div>

                <div class="space-y-6">
                    {#if data.oauthProviders.length > 0}
                        <div class="overflow-hidden rounded-lg border">
                            <div
                                class="bg-muted/50 text-muted-foreground grid grid-cols-[1.4fr_0.8fr_1fr_0.8fr] gap-4 px-4 py-3 text-sm font-medium">
                                <div>Provider</div>
                                <div>Status</div>
                                <div>Last updated</div>
                                <div class="text-right"></div>
                            </div>
                            {#each data.oauthProviders as provider (provider.provider)}
                                <div
                                    class="grid grid-cols-[1.4fr_0.8fr_1fr_0.8fr] items-center gap-4 border-t px-4 py-3 text-sm">
                                    <div class="flex items-center gap-2 font-medium">
                                        {#if oauthProviderIcons[provider.provider.split(':')[0]]}
                                            <img
                                                src={oauthProviderIcons[
                                                    provider.provider.split(':')[0]
                                                ]}
                                                alt={provider.displayName}
                                                class="h-5 w-5 shrink-0 object-contain" />
                                        {:else}
                                            <KeyRound
                                                class="text-muted-foreground h-5 w-5 shrink-0" />
                                        {/if}
                                        {provider.displayName}
                                    </div>
                                    <div>
                                        {#if provider.configured}
                                            <Badge variant="secondary">Configured</Badge>
                                        {:else}
                                            <Badge variant="outline">Not configured</Badge>
                                        {/if}
                                    </div>
                                    <div class="text-muted-foreground">
                                        {formatDate(
                                            provider.updatedAt,
                                            page.data.user?.configuration,
                                        )}
                                    </div>
                                    <div class="text-right">
                                        <Button
                                            size="sm"
                                            variant={provider.configured ? 'outline' : 'default'}
                                            class="cursor-pointer"
                                            onclick={() => (activeOAuthProvider = provider)}>
                                            {provider.configured ? 'Edit' : 'Add client'}
                                        </Button>
                                    </div>
                                </div>
                            {/each}
                        </div>
                        <div class="space-y-2">
                            <div class="text-sm font-medium">Shared redirect URI</div>
                            <p class="text-muted-foreground text-sm">
                                Use this callback URL when creating OAuth clients for your
                                providers.
                            </p>
                            <div class="flex gap-2">
                                <code
                                    class="bg-muted text-muted-foreground flex-1 rounded-md px-3 py-2 text-sm break-all">
                                    {data.oauthRedirectUri}
                                </code>
                                <Button
                                    variant="outline"
                                    class="cursor-pointer"
                                    onclick={copyRedirectUri}>
                                    {#if redirectUriCopied}
                                        <Check class="h-4 w-4 text-green-600" />
                                        Copied
                                    {:else}
                                        <Copy class="h-4 w-4" />
                                        Copy
                                    {/if}
                                </Button>
                            </div>
                        </div>
                    {:else}
                        <div class="py-12 text-center">
                            <p class="text-muted-foreground text-sm">
                                No OAuth-capable connector manifests are currently registered.
                            </p>
                        </div>
                    {/if}
                </div>
            </Tabs.Content>
            <Tabs.Content value="mcp" class="space-y-4">
                <McpTabContent
                    sources={data.mcpTab.sources}
                    manifestBySourceType={data.mcpTab.manifestBySourceType} />
            </Tabs.Content>
        </Tabs.Root>
    </div>
</div>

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

<ConnectorSetupFlow
    card={flowCard}
    step={flowStep}
    onContinue={continueSetup}
    onEditOAuthApp={editOAuthApp}
    onEditOrgSource={(sourceId, sourceType) => {
        closeFlow()
        goto(getConfigureUrl(sourceType as SourceType, sourceId))
    }}
    onRemoveOrgSource={(id, name) => {
        closeFlow()
        removeTarget = { id, name }
    }}
    onClose={closeFlow} />

{#if removeTarget}
    <RemoveSourceDialog
        open={true}
        sourceId={removeTarget.id}
        sourceName={removeTarget.name}
        onClose={() => (removeTarget = null)} />
{/if}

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
        onSaved={handleOAuthAppSaved}
        onCancel={handleOAuthAppCancel} />
{/if}
