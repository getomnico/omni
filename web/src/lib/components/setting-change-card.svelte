<script lang="ts">
    import { onDestroy, onMount } from 'svelte'
    import { ArrowRight, LoaderCircle, Settings } from '@lucide/svelte'
    import { Button } from '$lib/components/ui/button'
    import type { SettingChangeCard, SettingChangePreview } from '$lib/types/setting-change'

    type Props = {
        chatId: string
        approvalId: string
        /** Gets the card the user approved, or null when they turned it down. */
        onDecide: (card: SettingChangeCard | null) => Promise<void>
    }

    let { chatId, approvalId, onDecide }: Props = $props()

    let preview = $state<SettingChangePreview | null>(null)
    let loadFailed = $state(false)
    let sending = $state<'approved' | 'denied' | null>(null)
    const card = $derived(preview && 'card' in preview ? preview.card : null)

    let mounted = true
    onMount(load)
    onDestroy(() => (mounted = false))

    async function load() {
        loadFailed = false
        try {
            const response = await fetch(
                `/api/chat/${chatId}/approvals/${approvalId}/setting-change`,
            )
            if (!response.ok) throw new Error(`The server answered ${response.status}`)
            preview = (await response.json()) as SettingChangePreview
        } catch (error) {
            console.error('Failed to load a settings change', error)
            preview = null
            loadFailed = true
        }
    }

    async function decide(approved: SettingChangeCard | null) {
        if (sending) return
        sending = approved ? 'approved' : 'denied'
        try {
            await onDecide(approved)
            // Still here means it wasn't saved, maybe because the setting has changed since.
            if (mounted) await load()
        } finally {
            sending = null
        }
    }
</script>

<div
    class="bg-card mt-3 flex items-start gap-2.5 overflow-hidden rounded-[10px] border py-[9px] pr-2.5 pl-3 shadow-xs"
    data-testid="setting-change">
    <Settings class="text-muted-foreground mt-0.5 size-4 shrink-0" />
    <div class="min-w-0 flex-1 text-xs">
        <div class="text-sm leading-5 font-medium break-words">
            <span class="text-muted-foreground font-normal">Omni wants to</span>
            {card?.action ?? 'change a setting'}
        </div>
        {#if card}
            {#if card.from !== null && card.to !== null}
                <div class="flex flex-wrap items-center gap-x-1.5 leading-5">
                    <span class="text-muted-foreground break-words">{card.from}</span>
                    <ArrowRight class="text-muted-foreground size-3 shrink-0" aria-label="to" />
                    <span class="break-words">{card.to}</span>
                </div>
            {/if}
            {#if card.note}
                <div class="text-muted-foreground leading-5">{card.note}</div>
            {/if}
        {:else if preview && 'problem' in preview}
            <div class="text-muted-foreground leading-5">{preview.problem}</div>
        {:else if loadFailed}
            <div class="text-muted-foreground leading-5">
                Couldn't load this change.
                <button type="button" class="cursor-pointer underline" onclick={load}
                    >Try again</button>
            </div>
        {:else}
            <div class="text-muted-foreground leading-5">Loading…</div>
        {/if}
    </div>
    <div class="mt-[5px] flex shrink-0 items-center gap-1.5">
        <Button
            size="sm"
            variant="outline"
            class="bg-card h-7 cursor-pointer px-2.5 text-[12.5px]"
            disabled={sending !== null}
            onclick={() => decide(null)}>
            {#if sending === 'denied'}<LoaderCircle class="size-3 animate-spin" />{/if}
            {preview && !card ? 'Dismiss' : 'Deny'}
        </Button>
        {#if card || !preview}
            <Button
                size="sm"
                class="h-7 cursor-pointer px-2.5 text-[12.5px]"
                disabled={sending !== null || !card}
                onclick={() => decide(card)}>
                {#if sending === 'approved'}<LoaderCircle class="size-3 animate-spin" />{/if}
                Approve
            </Button>
        {/if}
    </div>
</div>
