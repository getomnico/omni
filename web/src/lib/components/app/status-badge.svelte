<script lang="ts" module>
    export type StatusTone = 'neutral' | 'info' | 'warning' | 'danger'
</script>

<script lang="ts">
    import type { Component } from 'svelte'
    import { LoaderCircle, TriangleAlert } from '@lucide/svelte'
    import * as Tooltip from '$lib/components/ui/tooltip'
    import { cn } from '$lib/utils'

    interface Props {
        tone: StatusTone
        label: string
        /** Replaces the tone's default icon. Pass null for no icon. */
        icon?: Component | null
        /** Spins the icon, for background work such as syncing. */
        spinning?: boolean
        tooltip?: string
        class?: string
    }

    let { tone, label, icon, spinning = false, tooltip, class: className }: Props = $props()

    const toneClasses: Record<StatusTone, string> = {
        neutral: 'bg-accent text-muted-foreground',
        info: 'bg-info text-info-foreground',
        warning: 'bg-warning text-warning-foreground',
        danger: 'bg-danger text-danger-foreground',
    }

    const defaultIcons: Record<StatusTone, Component | null> = {
        neutral: null,
        info: null,
        warning: TriangleAlert,
        danger: TriangleAlert,
    }

    const Icon = $derived(
        icon === undefined ? (spinning ? LoaderCircle : defaultIcons[tone]) : icon,
    )
</script>

{#snippet badge(props: Record<string, unknown> = {})}
    <span
        {...props}
        data-slot="status-badge"
        data-tone={tone}
        class={cn(
            'inline-flex h-5 shrink-0 items-center gap-1 rounded-sm px-1.5 text-xs font-medium whitespace-nowrap',
            toneClasses[tone],
            className,
        )}>
        {#if Icon}
            <Icon class={cn('size-3', spinning && 'animate-spin')} aria-hidden="true" />
        {/if}
        {label}
    </span>
{/snippet}

{#if tooltip}
    <Tooltip.Provider>
        <Tooltip.Root>
            <Tooltip.Trigger>
                {#snippet child({ props })}
                    {@render badge(props)}
                {/snippet}
            </Tooltip.Trigger>
            <Tooltip.Content>{tooltip}</Tooltip.Content>
        </Tooltip.Root>
    </Tooltip.Provider>
{:else}
    {@render badge()}
{/if}
