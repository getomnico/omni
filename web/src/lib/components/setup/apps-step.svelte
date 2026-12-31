<script lang="ts">
    import { invalidateAll } from '$app/navigation'
    import { resolve } from '$app/paths'
    import { EmptyState, List, ListRow, Section, StatusBadge } from '$lib/components/app'
    import { Button } from '$lib/components/ui/button'
    import { Input } from '$lib/components/ui/input'
    import OrgConnectorSetup from '$lib/components/connectors/org-connector-setup.svelte'
    import ConnectorNotEnabledDialog from '$lib/components/connectors/connector-not-enabled-dialog.svelte'
    import StartSourceButton from '$lib/components/sources/start-source-button.svelte'
    import { needsEnabling } from '$lib/connector-enablement'
    import ConnectorLogo from './connector-logo.svelte'
    import SyncBadge from './sync-badge.svelte'
    import { syncStatus } from './sync-summary'
    import type { AppsStepData } from '$lib/setup/core-steps'
    import type { SetupStepProps } from '$lib/setup/types'
    import { ChevronDown, Search } from '@lucide/svelte'

    let { data }: SetupStepProps = $props()

    const COLLAPSED_COUNT = 8

    const step = $derived(data as AppsStepData)
    const sourcesHref = resolve('/admin/settings/integrations')

    let query = $state('')
    let showAll = $state(false)
    let activeSetup = $state<string | null>(null)

    const searching = $derived(query.trim().length > 0)
    const matches = $derived.by(() => {
        const tokens = query.trim().toLowerCase().split(/\s+/).filter(Boolean)
        return step.connectors.filter((connector) => {
            const haystack = `${connector.name} ${connector.description}`.toLowerCase()
            return tokens.every((token) => haystack.includes(token))
        })
    })
    const shown = $derived(showAll || searching ? matches : matches.slice(0, COLLAPSED_COUNT))

    let notEnabled = $state<{ id: string; name: string } | null>(null)

    function add(connector: AppsStepData['connectors'][number]) {
        if (needsEnabling(connector, step.deployment)) notEnabled = connector
        else activeSetup = connector.id
    }

    async function setupDone() {
        activeSetup = null
        await invalidateAll()
    }
</script>

<div class="space-y-10">
    {#if step.connected.length > 0}
        <Section title="Connected sources">
            <List>
                {#each step.connected as source (source.sourceId)}
                    {@const sync = syncStatus(source.sync)}
                    <ListRow title={source.name} meta={sync.meta} href={sourcesHref}>
                        {#snippet icon()}<ConnectorLogo
                                connectorId={source.connectorId} />{/snippet}
                        {#snippet status()}
                            {#if source.canStart}
                                <StatusBadge tone="warning" label="Not started" />
                            {:else}
                                <SyncBadge status={sync} />
                            {/if}
                        {/snippet}
                        {#snippet trailing()}
                            {#if source.canStart}
                                <StartSourceButton sourceId={source.sourceId} />
                            {/if}
                        {/snippet}
                    </ListRow>
                {/each}
            </List>
        </Section>
    {/if}

    <Section
        title="Available sources"
        description="Add an app once to make it available to everyone.">
        {#snippet action()}
            <div class="relative w-56">
                <Search
                    class="text-muted-foreground pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2" />
                <Input
                    bind:value={query}
                    aria-label="Search sources"
                    placeholder="Search sources"
                    class="pl-9" />
            </div>
        {/snippet}
        {#if shown.length > 0}
            <List>
                {#each shown as connector (connector.id)}
                    <ListRow
                        title={connector.name}
                        meta={connector.org.available
                            ? connector.description
                            : connector.org.reason}
                        muted={!connector.org.available}>
                        {#snippet icon()}<ConnectorLogo connectorId={connector.id} />{/snippet}
                        {#snippet trailing()}
                            <Button
                                variant="outline"
                                size="sm"
                                aria-label="Add {connector.name}"
                                disabled={!connector.org.available}
                                onclick={() => add(connector)}>
                                Add
                            </Button>
                        {/snippet}
                    </ListRow>
                {/each}
            </List>
            {#if !showAll && !searching && matches.length > COLLAPSED_COUNT}
                <Button
                    variant="ghost"
                    size="sm"
                    class="text-muted-foreground mt-2"
                    onclick={() => (showAll = true)}>
                    Show all {matches.length} sources
                    <ChevronDown class="size-4" />
                </Button>
            {/if}
        {:else}
            <EmptyState size="inline" title={`No sources match "${query.trim()}"`}>
                {#snippet action()}
                    <Button variant="link" onclick={() => (query = '')}>Clear search</Button>
                {/snippet}
            </EmptyState>
        {/if}
    </Section>

    <p class="text-muted-foreground text-sm">
        People can also connect their own Gmail, Drive and other accounts after they sign in. Only
        they see what Omni finds in them.
    </p>
</div>

<ConnectorNotEnabledDialog
    connector={notEnabled}
    deployment={step.deployment}
    isAdmin
    onClose={() => (notEnabled = null)} />

<OrgConnectorSetup
    active={activeSetup}
    googleDwdEnabled={step.googleDwdEnabled}
    googleAdsOAuthConfigured={step.googleAdsOAuthConfigured}
    oauthRedirectUri={step.oauthRedirectUri}
    onSuccess={setupDone}
    onCancel={() => (activeSetup = null)} />
