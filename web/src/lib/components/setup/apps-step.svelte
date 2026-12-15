<script lang="ts">
    import { invalidateAll } from '$app/navigation'
    import { Button } from '$lib/components/ui/button'
    import { Input } from '$lib/components/ui/input'
    import ConnectorListItem from '$lib/components/connectors/connector-list-item.svelte'
    import OrgConnectorSetup from '$lib/components/connectors/org-connector-setup.svelte'
    import ConnectedRow from './connected-row.svelte'
    import StepHeading from './step-heading.svelte'
    import {
        connectorFallbackIcon,
        connectorIcon,
        connectorIconInvertsOnDark,
    } from '$lib/connectors/icons'
    import type { AppsStepData, ConnectedAppSync } from '$lib/setup/core-steps'
    import type { SetupStepProps } from '$lib/setup/types'
    import { ChevronDown, Search } from '@lucide/svelte'

    let { data }: SetupStepProps = $props()

    const COLLAPSED_COUNT = 8

    const step = $derived(data as AppsStepData)

    let query = $state('')
    let showAll = $state(false)
    let activeSetup = $state<string | null>(null)

    const matches = $derived.by(() => {
        const tokens = query.trim().toLowerCase().split(/\s+/).filter(Boolean)
        return step.connectors.filter((connector) => {
            const haystack = `${connector.name} ${connector.description}`.toLowerCase()
            return tokens.every((token) => haystack.includes(token))
        })
    })
    const shown = $derived(showAll || query.trim() ? matches : matches.slice(0, COLLAPSED_COUNT))

    function syncText(sync: ConnectedAppSync): string {
        switch (sync.state) {
            case 'waiting':
                return 'Waiting for its first sync.'
            case 'running':
                return 'Syncing now. You can keep going.'
            case 'completed':
                return sync.documentsProcessed === null
                    ? 'Synced.'
                    : `Synced ${sync.documentsProcessed.toLocaleString()} documents.`
            case 'failed':
                return 'The last sync failed. Open its settings to see why.'
            case 'cancelled':
                return 'The last sync was stopped.'
        }
    }

    async function setupDone() {
        activeSetup = null
        await invalidateAll()
    }
</script>

<StepHeading
    title="Connect your apps"
    description="Omni searches what you connect here. Each app syncs in the background, so you don't need to wait for it." />

{#if step.connected.length > 0}
    <div class="-mx-4 mt-6">
        {#each step.connected as app (app.sourceId)}
            <ConnectedRow
                name={app.name}
                meta={syncText(app.sync)}
                icon={app.connectorId ? connectorIcon(app.connectorId) : null}
                fallbackIcon={connectorFallbackIcon(app.connectorId)}
                invertOnDark={app.connectorId !== null &&
                    connectorIconInvertsOnDark(app.connectorId)}>
                {#snippet action()}
                    <Button
                        href="/admin/settings/integrations"
                        variant="ghost"
                        size="sm"
                        class="cursor-pointer">
                        Settings
                    </Button>
                {/snippet}
            </ConnectedRow>
        {/each}
    </div>
{/if}

<div class="mt-6 mb-2 flex items-center justify-between gap-4">
    <h2 class="text-muted-foreground text-sm font-medium">
        {step.connected.length > 0 ? 'More apps' : 'Apps'}
    </h2>
    <div class="relative w-56">
        <Search
            class="text-muted-foreground pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2" />
        <Input bind:value={query} placeholder="Search apps" class="pl-9" />
    </div>
</div>

<div class="-mx-4">
    {#each shown as connector (connector.id)}
        <ConnectorListItem
            name={connector.name}
            description={connector.description}
            icon={connectorIcon(connector.id)}
            fallbackIcon={connectorFallbackIcon(connector.id)}
            invertOnDark={connectorIconInvertsOnDark(connector.id)}
            disabled={!connector.org.available}
            title={connector.org.available ? undefined : connector.org.reason}
            onclick={() => (activeSetup = connector.id)} />
    {:else}
        <p class="text-muted-foreground px-4 py-3 text-sm">No apps match "{query}".</p>
    {/each}
</div>

{#if !showAll && !query.trim() && matches.length > COLLAPSED_COUNT}
    <button
        type="button"
        class="text-muted-foreground hover:text-foreground mt-2 flex cursor-pointer items-center gap-1 text-sm"
        onclick={() => (showAll = true)}>
        Show all {matches.length} apps <ChevronDown class="size-4" />
    </button>
{/if}

<p class="text-muted-foreground mt-6 border-t pt-4 text-sm">
    People can also connect their own Gmail, Drive and other accounts after they sign in. Only they
    will see those results.
</p>

<OrgConnectorSetup
    active={activeSetup}
    googleDwdEnabled={step.googleDwdEnabled}
    googleAdsOAuthConfigured={step.googleAdsOAuthConfigured}
    oauthRedirectUri={step.oauthRedirectUri}
    onSuccess={setupDone}
    onCancel={() => (activeSetup = null)} />
