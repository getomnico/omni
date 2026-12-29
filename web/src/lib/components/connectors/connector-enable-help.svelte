<script lang="ts">
    import { CopyField } from '$lib/components/app'
    import {
        COMPOSE_UP_COMMAND,
        composeProfile,
        enabledConnectorsLine,
        type ConnectorDeployment,
    } from '$lib/connector-enablement'
    import { ENABLE_CONNECTORS_DOCS_URL } from '$lib/utils/source-status'

    interface Props {
        connectorId: string
        deployment: ConnectorDeployment
        isAdmin: boolean
    }

    let { connectorId, deployment, isAdmin }: Props = $props()

    // Listed but not running means it failed or is still starting.
    const listed = $derived(
        deployment.composeConnectors?.includes(composeProfile(connectorId)) ?? false,
    )
</script>

<div class="space-y-3 text-sm">
    {#if !isAdmin}
        <p class="text-muted-foreground">Ask your admin to enable it.</p>
    {:else if deployment.composeConnectors}
        {#if !listed}
            <p class="text-muted-foreground">
                On the server, change this line in <code>.env</code>:
            </p>
            <CopyField
                label="line for .env"
                value={enabledConnectorsLine(deployment.composeConnectors, connectorId)} />
        {/if}
        <p class="text-muted-foreground">
            {listed ? 'Start it again' : 'Then apply it'} from the Omni directory:
        </p>
        <CopyField label="command" value={COMPOSE_UP_COMMAND} />
        <p class="text-muted-foreground text-sm">
            If you start Omni with a compose override file, add it with another <code>-f</code>.
        </p>
    {:else}
        <p class="text-muted-foreground">
            Enable it in your deployment.
            <a
                href={ENABLE_CONNECTORS_DOCS_URL}
                target="_blank"
                rel="noopener noreferrer"
                class="text-link hover:underline">How to enable connectors</a>
        </p>
    {/if}
</div>
