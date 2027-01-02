<script lang="ts">
    import { Plus, RefreshCw } from '@lucide/svelte'
    import type { Component } from 'svelte'
    import {
        EmptyState,
        List,
        ListRow,
        PageContainer,
        PageHeader,
        Section,
        SettingRow,
        SettingRows,
        SourceLogo,
        StatusBadge,
    } from '$lib/components/app'
    import { Button } from '$lib/components/ui/button'
    import { Switch } from '$lib/components/ui/switch'
    import { postFormAction } from '$lib/utils/form-action'
    import * as Tooltip from '$lib/components/ui/tooltip'
    import type { PageProps } from './$types'
    import googleLogo from '$lib/images/icons/google.svg'
    import googleAdsLogo from '$lib/images/icons/google-ads.svg'
    import darwinboxLogo from '$lib/images/icons/darwinbox.jpg'
    import slackLogo from '$lib/images/icons/slack.svg'
    import atlassianLogo from '$lib/images/icons/atlassian.svg'
    import hubspotLogo from '$lib/images/icons/hubspot.svg'
    import firefliesLogo from '$lib/images/icons/fireflies.svg'
    import microsoftLogo from '$lib/images/icons/microsoft.svg'
    import clickupLogo from '$lib/images/icons/clickup.svg'
    import notionLogo from '$lib/images/icons/notion.svg'
    import linearLogo from '$lib/images/icons/linear.svg'
    import githubLogo from '$lib/images/icons/github.svg'
    import nextcloudLogo from '$lib/images/icons/nextcloud.svg'
    import { connectorFallbackIcon, connectorIcon } from '$lib/connectors/icons'
    import { getSourceIconPath } from '$lib/utils/icons'
    import { isSyncDisabledSource } from '$lib/utils/sources'
    import { toast } from 'svelte-sonner'
    import McpTabContent from '$lib/components/mcp-tab-content.svelte'
    import OrgConnectorSetup from '$lib/components/connectors/org-connector-setup.svelte'
    import ConnectorNotEnabledDialog from '$lib/components/connectors/connector-not-enabled-dialog.svelte'
    import StartSourceButton from '$lib/components/sources/start-source-button.svelte'
    import { needsEnabling } from '$lib/connector-enablement'
    import { hasSyncChoices } from '$lib/utils/sources'
    import WindshiftServerSetup from '$lib/components/windshift-server-setup.svelte'
    import type { ConnectorSetupInfo as ConnectorCard } from '$lib/connector-setup'
    import OAuthAppsTable from '$lib/components/oauth-integrations/oauth-apps-table.svelte'
    import OAuthClientConfigDialog from '$lib/components/oauth-integrations/oauth-client-config-dialog.svelte'
    import UserLoginSettingsDialog from '$lib/components/connectors/user-login-settings-dialog.svelte'
    import type { UserLoginSettingsRow } from '$lib/user-login'
    import { SourceType } from '$lib/types'
    import { toolCountText } from '$lib/types/source-tools'
    import { getSourceNoun } from '$lib/utils/sources'
    import {
        ENABLE_CONNECTORS_DOCS_URL,
        sourceRowState,
        type SourceBadge,
    } from '$lib/utils/source-status'
    import { afterNavigate, goto, invalidateAll } from '$app/navigation'
    import { resolve } from '$app/paths'
    import { page } from '$app/state'
    import { onMount, onDestroy } from 'svelte'
    import { SvelteMap } from 'svelte/reactivity'
    import type { SyncRun } from '$lib/server/db/schema'

    let { data }: PageProps = $props()

    type SourceId = string
    // Sources that have never synced come back from the status stream with every run field null.
    type NeverSyncedEntry = { id: null; sourceId: SourceId }
    type SyncStatusPayload = {
        overall?: {
            latestSyncRuns?: (SyncRun | NeverSyncedEntry)[]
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
    let skipApprovals = $derived(data.skipApprovalsEnabled)
    let savingSkipApprovals = $state(false)

    async function setSkipApprovals(next: boolean) {
        skipApprovals = next
        savingSkipApprovals = true
        const outcome = await postFormAction('setSkipApprovals', { enabled: String(next) })
        savingSkipApprovals = false
        if (outcome.ok) toast.success('Saved')
        else {
            skipApprovals = data.skipApprovalsEnabled
            toast.error(outcome.error)
        }
    }
    let latestSyncRuns = $state<Map<SourceId, SyncRun>>(data.latestSyncRuns)
    let sourceHealth = $state<Map<SourceId, 'healthy' | 'unhealthy'>>(data.sourceHealth)
    let documentCounts = $state<Record<SourceId, number>>({})
    let eventSource = $state<EventSource | null>(null)
    const activeTab = $derived.by(() => {
        const tab = page.url.searchParams.get('tab')
        return tab === 'oauth' || tab === 'mcp' ? tab : 'sources'
    })
    const halfway = $derived(Math.ceil(data.connectorCards.length / 2))
    const availableColumns = $derived([
        data.connectorCards.slice(0, halfway),
        data.connectorCards.slice(halfway),
    ])
    const requestedOAuthProvider = () =>
        data.oauthProviders.find((app) => app.provider === page.url.searchParams.get('provider')) ??
        null
    let activeOAuthProvider = $state<OAuthProvider | null>(requestedOAuthProvider())
    const windshiftConfigured = $derived(Boolean(data.windshiftEffectiveBaseUrl))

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
                        if (sync.id === null) continue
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

    let activeUserLogin = $state<UserLoginSettingsRow | null>(null)

    async function userLoginSaved() {
        activeUserLogin = null
        toast.success('Saved')
        await invalidateAll()
    }

    let notEnabled = $state<{ id: string; name: string } | null>(null)

    function setUpOrg(card: ConnectorCard) {
        if (data.connectorDeployment && needsEnabling(card, data.connectorDeployment)) {
            notEnabled = card
            return
        }
        activeSetup = card.id
    }

    function cardFor(sourceType: string): ConnectorCard | undefined {
        return data.connectorCards.find((card) => card.sourceTypes.includes(sourceType))
    }

    function showEnableHelp(sourceType: string) {
        notEnabled = cardFor(sourceType) ?? null
    }

    function scopesForProvider(provider: string): string[] {
        return (
            data.connectorCards.find((card) => card.oauthProvider === provider)?.oauthScopes ?? []
        )
    }

    // Setup always offers delegation. The Google connector decides at launch
    // whether it supports it, so an org-wide source can end up without it.
    const DWD_UNAVAILABLE_BADGE: SourceBadge = {
        tone: 'warning',
        label: 'Delegation off',
        tooltip:
            "The Google connector runs without domain-wide delegation, so this source can't sync. Turn delegation on for the connector, or ask users to connect their own accounts.",
    }

    function usesDomainWideDelegation(sourceType: string): boolean {
        return (
            sourceType === SourceType.GOOGLE_DRIVE ||
            sourceType === SourceType.GMAIL ||
            sourceType === SourceType.GOOGLE_CHAT
        )
    }

    // Not a page reload, which would drop the toast that says what happened.
    async function handleSetupSuccess() {
        activeSetup = null
        await invalidateAll()
    }

    function closeSetup() {
        activeSetup = null
    }

    // A setup form on this page can link to an app's form.
    afterNavigate(() => {
        activeOAuthProvider = requestedOAuthProvider()
        if (activeOAuthProvider) activeSetup = null
    })

    function closeOAuthDialog() {
        activeOAuthProvider = null
        if (page.url.searchParams.has('provider')) {
            void goto(resolve('/admin/settings/integrations?tab=oauth'), {
                replaceState: true,
                noScroll: true,
                keepFocus: true,
            })
        }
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
    <title>Sources - Settings - Omni</title>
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
    </PageHeader>

    {#if activeTab === 'sources'}
        <div class="space-y-10">
            <SettingRows>
                <SettingRow
                    label="Let users skip approvals"
                    for="skip-approvals"
                    description="When on, users can use auto-approve mode and always allow actions they choose. Actions in a source also need write tools allowed there. Auto-approve also covers saving a memory the user asked for.">
                    <Switch
                        id="skip-approvals"
                        class="cursor-pointer"
                        checked={skipApprovals}
                        disabled={savingSkipApprovals}
                        onCheckedChange={setSkipApprovals} />
                </SettingRow>
            </SettingRows>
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
                                documentCount: documentCounts[source.id] ?? null,
                                noun,
                                connectorStopped:
                                    data.connectorRunState?.stoppedSourceTypes.includes(
                                        source.sourceType,
                                    ) ?? false,
                                startsOnDemand: data.connectorRunState?.startsOnDemand ?? false,
                                hasSyncChoices: hasSyncChoices(source.sourceType),
                                createdAt: source.createdAt,
                            })}
                            {@const dwdUnavailable =
                                !data.googleDwdEnabled &&
                                usesDomainWideDelegation(source.sourceType)}
                            {@const badge = dwdUnavailable ? DWD_UNAVAILABLE_BADGE : state.badge}
                            {@const canConfigure = !isPushed && !dwdUnavailable}
                            {@const canSync =
                                source.isActive &&
                                !isSyncDisabled &&
                                !isPushed &&
                                !state.connectorWait}
                            {@const toolCount = data.toolCounts[source.id] ?? 0}
                            <ListRow
                                title={source.name}
                                meta={[state.meta, toolCount > 0 ? toolCountText(toolCount) : null]
                                    .filter(Boolean)
                                    .join(' · ')}
                                muted={state.muted}
                                href={canConfigure
                                    ? getConfigureUrl(source.sourceType as SourceType, source.id)
                                    : undefined}>
                                {#snippet icon()}
                                    {@render connectorLogo(
                                        getSourceIconPath(source.sourceType as SourceType),
                                        connectorFallbackIcon(source.sourceType),
                                    )}
                                {/snippet}
                                {#snippet status()}
                                    {#if badge}
                                        <StatusBadge
                                            tone={badge.tone}
                                            label={badge.label}
                                            tooltip={badge.tooltip}
                                            spinning={badge.spinning} />
                                    {/if}
                                {/snippet}
                                {#snippet trailing()}
                                    {#if state.connectorWait === 'not_running'}
                                        {#if data.connectorRunState?.startsOnDemand || !cardFor(source.sourceType)}
                                            <a
                                                href={ENABLE_CONNECTORS_DOCS_URL}
                                                target="_blank"
                                                rel="noopener noreferrer"
                                                class="text-muted-foreground hover:text-foreground text-sm underline-offset-4 hover:underline">
                                                How to enable it
                                            </a>
                                        {:else}
                                            <Button
                                                variant="ghost"
                                                size="sm"
                                                onclick={() => showEnableHelp(source.sourceType)}>
                                                How to enable it
                                            </Button>
                                        {/if}
                                    {/if}
                                    <!-- Sources with choices are started from their settings page. -->
                                    {#if state.canStart && !isPushed && !dwdUnavailable && !hasSyncChoices(source.sourceType)}
                                        <StartSourceButton sourceId={source.id} />
                                    {/if}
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

            <Section
                id="available-sources"
                title="Available sources"
                description="Add an app once to make it available to everyone.">
                <div class="grid items-start gap-x-8 lg:grid-cols-2">
                    {#each availableColumns as column, index (index)}
                        <List label={`Available sources, part ${index + 1}`}>
                            {#each column as card (card.id)}
                                <ListRow
                                    title={card.name}
                                    meta={card.id === 'windshift' && data.windshiftEffectiveBaseUrl
                                        ? data.windshiftEffectiveBaseUrl
                                        : card.description}>
                                    {#snippet icon()}
                                        {@render connectorLogo(
                                            connectorIcon(card.id),
                                            connectorFallbackIcon(card.id),
                                        )}
                                    {/snippet}
                                    {#snippet trailing()}
                                        {#if card.id === 'windshift'}
                                            <Button
                                                variant="outline"
                                                size="sm"
                                                aria-label={windshiftConfigured
                                                    ? 'Edit Windshift server URL'
                                                    : 'Add Windshift'}
                                                onclick={() => setUpOrg(card)}>
                                                {windshiftConfigured ? 'Edit' : 'Add'}
                                            </Button>
                                        {:else}
                                            <Button
                                                variant="outline"
                                                size="sm"
                                                aria-label={`Add ${card.name}`}
                                                disabled={!card.org.available}
                                                title={card.org.available
                                                    ? undefined
                                                    : card.org.reason}
                                                onclick={() => setUpOrg(card)}>Add</Button>
                                        {/if}
                                    {/snippet}
                                </ListRow>
                            {/each}
                        </List>
                    {/each}
                </div>
            </Section>

            {#if data.userLoginRows.length > 0}
                <Section
                    title="User connections"
                    description="Users connect their own account. Only they can find its content.">
                    <List label="User connections">
                        {#each data.userLoginRows as row (row.id)}
                            <ListRow
                                title={row.name}
                                meta={row.enabled ? row.servers.join(' · ') : 'Off'}>
                                {#snippet icon()}
                                    {@render connectorLogo(
                                        connectorIcon(row.id),
                                        connectorFallbackIcon(row.id),
                                    )}
                                {/snippet}
                                {#snippet trailing()}
                                    <Button
                                        variant="outline"
                                        size="sm"
                                        class="cursor-pointer"
                                        aria-label={`Edit user connections for ${row.name}`}
                                        onclick={() => (activeUserLogin = row)}>Edit</Button>
                                {/snippet}
                            </ListRow>
                        {/each}
                    </List>
                </Section>
            {/if}
        </div>
    {:else if activeTab === 'oauth'}
        <OAuthAppsTable
            apps={data.oauthProviders}
            redirectUri={data.oauthRedirectUri}
            userConfiguration={page.data.user?.configuration}
            iconFor={(provider) => oauthProviderIcons[provider.split(':')[0]]}
            onEdit={(app) => (activeOAuthProvider = app)} />
    {:else}
        <McpTabContent
            bind:addOpen={mcpAddOpen}
            sources={data.mcpTab.sources}
            manifestBySourceType={data.mcpTab.manifestBySourceType} />
    {/if}
</PageContainer>

<OrgConnectorSetup
    active={activeSetup}
    googleDwdEnabled={data.googleDwdEnabled}
    googleAdsOAuthApp={data.googleAdsOAuthApp}
    oauthRedirectUri={data.oauthRedirectUri}
    onSuccess={handleSetupSuccess}
    onCancel={closeSetup} />

{#if data.connectorDeployment}
    <ConnectorNotEnabledDialog
        connector={notEnabled}
        deployment={data.connectorDeployment}
        isAdmin
        onClose={() => (notEnabled = null)} />
{/if}

{#if activeUserLogin}
    <UserLoginSettingsDialog
        connector={activeUserLogin}
        onSaved={userLoginSaved}
        onClose={() => (activeUserLogin = null)} />
{/if}

<WindshiftServerSetup
    open={activeSetup === 'windshift'}
    baseUrl={data.windshiftEffectiveBaseUrl ?? ''}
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
