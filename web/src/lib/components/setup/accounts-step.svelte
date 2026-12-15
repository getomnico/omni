<script lang="ts">
    import { resolve } from '$app/paths'
    import { Button } from '$lib/components/ui/button'
    import ConnectorListItem from '$lib/components/connectors/connector-list-item.svelte'
    import GoogleOAuthSetup from '$lib/components/google-oauth-setup.svelte'
    import ConnectedRow from './connected-row.svelte'
    import StepHeading from './step-heading.svelte'
    import {
        connectorFallbackIcon,
        connectorIcon,
        connectorIconInvertsOnDark,
    } from '$lib/connectors/icons'
    import type { PersonalConnectorOffer } from '$lib/personal-connections'
    import type { AccountsStepData, PersonalApp } from '$lib/setup/core-steps'
    import type { SetupStepProps } from '$lib/setup/types'
    import { syncSummary } from './sync-summary'

    let { data }: SetupStepProps = $props()

    const RETURN_TO = '/setup/accounts'

    const step = $derived(data as AccountsStepData)
    const google = $derived(step.available.find((offer) => offer.id === 'google'))

    let googleSetupOpen = $state(false)

    function connect(offer: PersonalConnectorOffer) {
        if (offer.id === 'google') {
            googleSetupOpen = true
            return
        }
        const params = new URLSearchParams({
            source_types: offer.connectableSourceTypes.join(','),
            return_to: RETURN_TO,
        })
        window.location.href = `/api/oauth/start?${params}`
    }

    function meta(app: PersonalApp): string {
        return app.needsDriveFolders
            ? 'Choose which folders Omni should search.'
            : syncSummary(app.sync)
    }
</script>

<StepHeading
    title="Connect your own accounts"
    description="Omni can also search your own email and files. Only you will see what it finds in them." />

{#if step.connected.length > 0}
    <div class="-mx-4 mt-6">
        {#each step.connected as app (app.sourceId)}
            <ConnectedRow
                name={app.name}
                meta={meta(app)}
                icon={app.connectorId ? connectorIcon(app.connectorId) : null}
                fallbackIcon={connectorFallbackIcon(app.connectorId)}
                invertOnDark={app.connectorId !== null &&
                    connectorIconInvertsOnDark(app.connectorId)}>
                {#snippet action()}
                    <Button
                        href="/settings/integrations"
                        variant={app.needsDriveFolders ? 'outline' : 'ghost'}
                        size="sm"
                        class="cursor-pointer">
                        {app.needsDriveFolders ? 'Choose folders' : 'Settings'}
                    </Button>
                {/snippet}
            </ConnectedRow>
        {/each}
    </div>
{/if}

{#if step.available.length > 0}
    {#if step.connected.length > 0}
        <h2 class="text-muted-foreground mt-6 mb-2 text-sm font-medium">More accounts</h2>
    {/if}
    <div class="-mx-4 {step.connected.length > 0 ? '' : 'mt-6'}">
        {#each step.available as offer (offer.id)}
            {#if offer.id === 'windshift'}
                <!-- Windshift asks for the server address first, which its Settings page handles. -->
                <a
                    href={resolve('/settings/integrations')}
                    class="hover:bg-foreground/5 block cursor-pointer rounded-2xl">
                    <ConnectorListItem
                        name={offer.name}
                        description={offer.description}
                        icon={connectorIcon(offer.id)}
                        fallbackIcon={connectorFallbackIcon(offer.id)} />
                </a>
            {:else}
                <ConnectorListItem
                    name={offer.name}
                    description={offer.description}
                    icon={connectorIcon(offer.id)}
                    fallbackIcon={connectorFallbackIcon(offer.id)}
                    invertOnDark={connectorIconInvertsOnDark(offer.id)}
                    onclick={() => connect(offer)} />
            {/if}
        {/each}
    </div>
{/if}

<GoogleOAuthSetup
    open={googleSetupOpen}
    connectedSourceTypes={google?.connectedSourceTypes ?? []}
    coveredSourceTypes={google?.coveredSourceTypes ?? []}
    returnTo={RETURN_TO}
    onCancel={() => (googleSetupOpen = false)} />
