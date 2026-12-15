<script lang="ts" module>
    export type AlertTone = 'info' | 'warning' | 'danger'
</script>

<script lang="ts">
    import type { Snippet } from 'svelte'
    import { Check, ChevronDown, Copy, Info, TriangleAlert } from '@lucide/svelte'
    import { cn, copyTextToClipboard } from '$lib/utils'

    interface Props {
        tone: AlertTone
        title: string
        description?: string | Snippet
        /** One outline sm button, such as Retry. */
        action?: Snippet
        /** One link shown next to the Details toggle. */
        link?: Snippet
        /** The raw error, revealed by "Details". */
        details?: string
        class?: string
    }

    let { tone, title, description, action, link, details, class: className }: Props = $props()

    let detailsOpen = $state(false)
    let copied = $state(false)

    const toneClasses: Record<AlertTone, { box: string; icon: string }> = {
        info: { box: 'bg-info', icon: 'text-info-foreground' },
        warning: { box: 'bg-warning', icon: 'text-warning-foreground' },
        danger: { box: 'bg-danger', icon: 'text-danger-foreground' },
    }

    const Icon = $derived(tone === 'info' ? Info : TriangleAlert)

    async function copyDetails() {
        if (!details) return
        await copyTextToClipboard(details)
        copied = true
        setTimeout(() => (copied = false), 1500)
    }
</script>

<div
    data-slot="inline-alert"
    data-tone={tone}
    role={tone === 'danger' ? 'alert' : 'status'}
    class={cn('flex gap-3 rounded-lg p-4 text-sm', toneClasses[tone].box, className)}>
    <Icon class={cn('mt-0.5 size-4 shrink-0', toneClasses[tone].icon)} aria-hidden="true" />
    <div class="min-w-0 flex-1">
        <div class="text-foreground font-medium">{title}</div>
        {#if description}
            <div class="text-muted-foreground">
                {#if typeof description === 'string'}
                    {description}
                {:else}
                    {@render description()}
                {/if}
            </div>
        {/if}
        {#if details || link}
            <div class="mt-2 flex items-center gap-4">
                {#if details}
                    <button
                        type="button"
                        class="text-muted-foreground hover:text-foreground focus-visible:ring-ring inline-flex cursor-pointer items-center gap-1 rounded-sm transition-colors duration-150 outline-none focus-visible:ring-2"
                        aria-expanded={detailsOpen}
                        onclick={() => (detailsOpen = !detailsOpen)}>
                        Details
                        <ChevronDown
                            class={cn(
                                'size-4 transition-transform duration-200',
                                detailsOpen && 'rotate-180',
                            )} />
                    </button>
                {/if}
                {#if link}
                    {@render link()}
                {/if}
            </div>
        {/if}
        {#if details && detailsOpen}
            <div class="bg-background/60 relative mt-2 rounded-md p-3 pr-10">
                <pre
                    class="text-muted-foreground font-mono text-xs break-words whitespace-pre-wrap">{details}</pre>
                <button
                    type="button"
                    class="text-muted-foreground hover:bg-accent hover:text-foreground focus-visible:ring-ring absolute top-1 right-1 inline-flex size-8 cursor-pointer items-center justify-center rounded-md transition-colors duration-150 outline-none focus-visible:ring-2"
                    aria-label={copied ? 'Copied' : 'Copy details'}
                    onclick={copyDetails}>
                    {#if copied}
                        <Check class="size-4" />
                    {:else}
                        <Copy class="size-4" />
                    {/if}
                </button>
            </div>
        {/if}
    </div>
    {#if action}
        <div class="shrink-0">
            {@render action()}
        </div>
    {/if}
</div>
