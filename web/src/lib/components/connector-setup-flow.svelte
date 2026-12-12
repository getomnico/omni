<script lang="ts">
    import * as Dialog from '$lib/components/ui/dialog'
    import { Button } from '$lib/components/ui/button'
    import type { ConnectorCard } from '$lib/connector-setup'

    export type FlowStep = 'manage'

    interface Props {
        card: ConnectorCard | null
        step: FlowStep | null
        onSetUpOrg: (card: ConnectorCard) => void
        onEditOAuthApp: (card: ConnectorCard) => void
        onEditOrgSource: (sourceId: string, sourceType: string) => void
        onRemoveOrgSource: (sourceId: string, sourceName: string) => void
        onClose: () => void
    }

    let {
        card,
        step,
        onSetUpOrg,
        onEditOAuthApp,
        onEditOrgSource,
        onRemoveOrgSource,
        onClose,
    }: Props = $props()

    function orgSummary(c: ConnectorCard): string {
        if (c.orgSources.length === 0) return 'Not set up'
        const active = c.orgSources.some((source) => source.isActive)
        return `${active ? 'Syncing' : 'Paused'} · ${[...new Set(c.orgSources.map((s) => s.filter))].join(', ')}`
    }
</script>

<Dialog.Root open={card !== null && step === 'manage'} onOpenChange={(o) => !o && onClose()}>
    <Dialog.Content class="max-w-xl">
        {#if card}
            <Dialog.Header>
                <Dialog.Title>{card.name}</Dialog.Title>
            </Dialog.Header>

            <div class="divide-y rounded-lg border">
                <div class="space-y-2 p-4">
                    <div class="flex items-center justify-between gap-4">
                        <div>
                            <div class="font-medium">Organization connection</div>
                            <div class="text-muted-foreground text-sm">
                                {#if card.org.available}
                                    {orgSummary(card)}
                                {:else}
                                    {card.org.reason}
                                {/if}
                            </div>
                        </div>
                        {#if card.org.available && card.orgSources.length === 0}
                            <Button
                                size="sm"
                                class="cursor-pointer"
                                onclick={() => onSetUpOrg(card)}>Set up</Button>
                        {/if}
                    </div>
                    {#each card.orgSources as source (source.id)}
                        <div
                            class="bg-muted/40 flex items-center justify-between gap-3 rounded-md px-3 py-2 text-sm">
                            <div class="min-w-0">
                                <div class="truncate font-medium">{source.name}</div>
                                <div class="text-muted-foreground text-xs">
                                    {source.isActive ? 'Enabled' : 'Disabled'} · {source.filter}
                                </div>
                            </div>
                            <div class="flex shrink-0 gap-2">
                                <Button
                                    size="sm"
                                    variant="outline"
                                    class="cursor-pointer"
                                    onclick={() => onEditOrgSource(source.id, source.sourceType)}>
                                    Edit
                                </Button>
                                <Button
                                    size="sm"
                                    variant="outline"
                                    class="text-destructive cursor-pointer"
                                    onclick={() => onRemoveOrgSource(source.id, source.name)}>
                                    Remove
                                </Button>
                            </div>
                        </div>
                    {/each}
                </div>

                <div class="flex items-center justify-between gap-4 p-4">
                    <div>
                        <div class="font-medium">Individual connections</div>
                        <div class="text-muted-foreground text-sm">
                            {#if !card.individual.available}
                                {card.individual.reason}
                            {:else if card.oauthConfigured}
                                Available · {card.individualConnections}
                                {card.individualConnections === 1 ? 'person' : 'people'} connected
                            {:else}
                                Not set up. Set it up from Personal → Integrations.
                            {/if}
                        </div>
                    </div>
                    {#if card.individual.available}
                        {#if card.oauthConfigured}
                            <Button
                                size="sm"
                                variant="outline"
                                class="cursor-pointer"
                                onclick={() => onEditOAuthApp(card)}>OAuth app</Button>
                        {/if}
                    {/if}
                </div>
            </div>

            <Dialog.Footer>
                <Button variant="outline" class="cursor-pointer" onclick={onClose}>Close</Button>
            </Dialog.Footer>
        {/if}
    </Dialog.Content>
</Dialog.Root>
