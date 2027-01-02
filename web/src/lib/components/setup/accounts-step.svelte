<script lang="ts">
    import { resolve } from '$app/paths'
    import { List, ListRow, Section, StatusBadge } from '$lib/components/app'
    import { Button } from '$lib/components/ui/button'
    import GoogleOAuthSetup from '$lib/components/google-oauth-setup.svelte'
    import ConnectorNotEnabledDialog from '$lib/components/connectors/connector-not-enabled-dialog.svelte'
    import { needsEnabling } from '$lib/connector-enablement'
    import ConnectorLogo from './connector-logo.svelte'
    import SyncBadge from './sync-badge.svelte'
    import { syncStatus } from './sync-summary'
    import type { PersonalConnectorOffer } from '$lib/personal-connections'
    import type { AccountsStepData } from '$lib/setup/core-steps'
    import type { SetupStepProps } from '$lib/setup/types'

    let { data }: SetupStepProps = $props()

    const RETURN_TO = '/setup/accounts'

    const step = $derived(data as AccountsStepData)
    const google = $derived(step.available.find((offer) => offer.id === 'google'))
    const connectionsHref = resolve('/settings/integrations')

    let googleSetupOpen = $state(false)

    let notEnabled = $state<PersonalConnectorOffer | null>(null)

    function connect(offer: PersonalConnectorOffer) {
        if (needsEnabling(offer, step.deployment)) {
            notEnabled = offer
            return
        }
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
</script>

<div class="space-y-10">
    {#if step.connected.length > 0}
        <Section title="Your connections">
            <List>
                {#each step.connected as connection (connection.sourceId)}
                    {@const sync = syncStatus(connection.sync)}
                    <ListRow
                        title={connection.name}
                        meta={connection.needsDriveFolders
                            ? 'Choose which folders Omni can search.'
                            : sync.meta}
                        href={connection.needsDriveFolders ? undefined : connectionsHref}>
                        {#snippet icon()}<ConnectorLogo
                                connectorId={connection.connectorId} />{/snippet}
                        {#snippet status()}
                            {#if connection.needsDriveFolders}
                                <StatusBadge tone="neutral" label="Pending" />
                            {:else}
                                <SyncBadge status={sync} />
                            {/if}
                        {/snippet}
                        {#snippet trailing()}
                            {#if connection.needsDriveFolders}
                                <Button href={connectionsHref} variant="outline" size="sm">
                                    Choose folders
                                </Button>
                            {/if}
                        {/snippet}
                    </ListRow>
                {/each}
            </List>
        </Section>
    {/if}

    {#if step.available.length > 0}
        <Section title={step.connected.length > 0 ? 'More accounts' : 'Accounts you can connect'}>
            <List>
                {#each step.available as offer (offer.id)}
                    <ListRow title={offer.name} meta={offer.description}>
                        {#snippet icon()}<ConnectorLogo connectorId={offer.id} />{/snippet}
                        {#snippet trailing()}
                            {#if offer.id === 'windshift' || offer.userLogin}
                                <!-- These ask for a server or a login first, which the Connections page handles. -->
                                <Button
                                    href={connectionsHref}
                                    variant="outline"
                                    size="sm"
                                    aria-label="Connect {offer.name}">
                                    Connect
                                </Button>
                            {:else}
                                <Button
                                    variant="outline"
                                    size="sm"
                                    aria-label="Connect {offer.name}"
                                    onclick={() => connect(offer)}>
                                    Connect
                                </Button>
                            {/if}
                        {/snippet}
                    </ListRow>
                {/each}
            </List>
        </Section>
    {/if}
</div>

<ConnectorNotEnabledDialog
    connector={notEnabled}
    deployment={step.deployment}
    isAdmin={step.isAdmin}
    onClose={() => (notEnabled = null)} />

<GoogleOAuthSetup
    open={googleSetupOpen}
    connectedSourceTypes={google?.connectedSourceTypes ?? []}
    coveredSourceTypes={google?.coveredSourceTypes ?? []}
    returnTo={RETURN_TO}
    onCancel={() => (googleSetupOpen = false)} />
