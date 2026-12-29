<script lang="ts">
    import * as Dialog from '$lib/components/ui/dialog'
    import type { ConnectorDeployment } from '$lib/connector-enablement'
    import ConnectorEnableHelp from './connector-enable-help.svelte'

    interface Props {
        connector: { id: string; name: string } | null
        deployment: ConnectorDeployment
        isAdmin: boolean
        onClose: () => void
    }

    let { connector, deployment, isAdmin, onClose }: Props = $props()
</script>

<Dialog.Root open={connector !== null} onOpenChange={(open) => !open && onClose()}>
    <Dialog.Content class="sm:max-w-2xl">
        {#if connector}
            <Dialog.Header>
                <Dialog.Title>{connector.name} isn't enabled on this server</Dialog.Title>
                {#if isAdmin}
                    <Dialog.Description>Enable it, then come back here.</Dialog.Description>
                {/if}
            </Dialog.Header>
            <ConnectorEnableHelp connectorId={connector.id} {deployment} {isAdmin} />
        {/if}
    </Dialog.Content>
</Dialog.Root>
