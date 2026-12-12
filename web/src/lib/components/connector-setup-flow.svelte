<script lang="ts">
    import * as Dialog from '$lib/components/ui/dialog'
    import { Button } from '$lib/components/ui/button'
    import { CircleCheck } from '@lucide/svelte'
    import type { ConnectorCard, SetupMode } from '$lib/connector-setup'

    export type FlowStep = 'choose' | 'manage' | 'ready'

    interface Props {
        card: ConnectorCard | null
        step: FlowStep | null
        onContinue: (card: ConnectorCard, mode: SetupMode) => void
        onEditOAuthApp: (card: ConnectorCard) => void
        onEditOrgSource: (sourceId: string, sourceType: string) => void
        onRemoveOrgSource: (sourceId: string, sourceName: string) => void
        onClose: () => void
    }

    let {
        card,
        step,
        onContinue,
        onEditOAuthApp,
        onEditOrgSource,
        onRemoveOrgSource,
        onClose,
    }: Props = $props()

    let selected = $state<SetupMode>('individual')

    $effect(() => {
        if (card && step === 'choose') {
            selected = card.individual.available ? 'individual' : 'org'
        }
    })

    const connectUrl = $derived(
        card
            ? `/api/oauth/start?source_types=${card.personalSourceTypes.join(',')}&return_to=${encodeURIComponent('/settings/integrations?success=connected')}`
            : '',
    )

    function orgSummary(c: ConnectorCard): string {
        if (c.orgSources.length === 0) return 'Not set up'
        const active = c.orgSources.some((source) => source.isActive)
        return `${active ? 'Syncing' : 'Paused'} · ${[...new Set(c.orgSources.map((s) => s.filter))].join(', ')}`
    }
</script>

<Dialog.Root open={card !== null && step === 'choose'} onOpenChange={(o) => !o && onClose()}>
    <Dialog.Content class="max-w-lg">
        {#if card}
            <Dialog.Header>
                <Dialog.Title>How should people connect {card.name}?</Dialog.Title>
            </Dialog.Header>

            <div class="space-y-3 py-2">
                {#each [{ mode: 'individual' as const, title: 'Each person connects their own account', body: 'People search and act on their own data. You create one OAuth app, then everyone signs in themselves.', offer: card.individual }, { mode: 'org' as const, title: 'One connection for the organization', body: "You connect once. Omni syncs the people you choose and keeps each person's permissions.", offer: card.org }] as option (option.mode)}
                    {@const disabled = !option.offer.available}
                    <button
                        type="button"
                        {disabled}
                        aria-pressed={selected === option.mode}
                        class={`flex w-full items-start gap-3 rounded-lg border p-3 text-left ${
                            disabled
                                ? 'cursor-not-allowed opacity-60'
                                : 'cursor-pointer ' +
                                  (selected === option.mode ? 'border-primary bg-primary/5' : '')
                        }`}
                        onclick={() => (selected = option.mode)}>
                        <span
                            class={`mt-1 h-4 w-4 shrink-0 rounded-full border ${selected === option.mode && !disabled ? 'border-primary border-[5px]' : ''}`}
                        ></span>
                        <span class="min-w-0">
                            <span class="block font-medium">{option.title}</span>
                            <span class="text-muted-foreground block text-sm">{option.body}</span>
                            {#if !option.offer.available}
                                <span class="mt-1 block text-sm text-amber-700 dark:text-amber-400">
                                    {option.offer.reason}
                                </span>
                            {/if}
                        </span>
                    </button>
                {/each}
                <p class="text-muted-foreground text-sm">You can add the other one later.</p>
            </div>

            <Dialog.Footer>
                <Button variant="outline" class="cursor-pointer" onclick={onClose}>Cancel</Button>
                <Button class="cursor-pointer" onclick={() => onContinue(card, selected)}>
                    Continue
                </Button>
            </Dialog.Footer>
        {/if}
    </Dialog.Content>
</Dialog.Root>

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
                                onclick={() => onContinue(card, 'org')}>Set up</Button>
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
                                Not set up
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
                        {:else}
                            <Button
                                size="sm"
                                class="cursor-pointer"
                                onclick={() => onContinue(card, 'individual')}>Set up</Button>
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

<Dialog.Root open={card !== null && step === 'ready'} onOpenChange={(o) => !o && onClose()}>
    <Dialog.Content class="max-w-md">
        {#if card}
            <Dialog.Header>
                <Dialog.Title class="flex items-center gap-2">
                    <CircleCheck class="h-5 w-5 text-green-600" />
                    {card.name} is ready
                </Dialog.Title>
                <Dialog.Description>
                    Everyone can now connect their own {card.name} account from Settings → Integrations.
                    {#if card.youAreCovered}
                        Your organization connection already covers your own account.
                    {/if}
                </Dialog.Description>
            </Dialog.Header>
            <Dialog.Footer>
                <Button variant="outline" class="cursor-pointer" onclick={onClose}>Done</Button>
                {#if !card.youAreCovered}
                    <Button class="cursor-pointer" href={connectUrl}>Connect your account</Button>
                {/if}
            </Dialog.Footer>
        {/if}
    </Dialog.Content>
</Dialog.Root>
