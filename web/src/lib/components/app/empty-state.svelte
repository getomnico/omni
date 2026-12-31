<script lang="ts">
    import type { Component, Snippet } from 'svelte'
    import { cn } from '$lib/utils'

    interface Props {
        title: string
        description?: string
        icon?: Component
        size?: 'page' | 'inline'
        action?: Snippet
        class?: string
    }

    let {
        title,
        description,
        icon: Icon,
        size = 'page',
        action,
        class: className,
    }: Props = $props()
</script>

<div
    data-slot="empty-state"
    class={cn(
        'flex flex-col items-center text-center',
        size === 'page' ? 'px-6 py-16' : 'px-6 py-10',
        className,
    )}>
    {#if Icon && size === 'page'}
        <div class="bg-muted flex size-12 items-center justify-center rounded-xl">
            <Icon class="text-muted-foreground size-5" aria-hidden="true" />
        </div>
    {/if}
    <div
        class={cn(
            size === 'page' ? 'text-base font-semibold' : 'text-sm font-medium',
            Icon && size === 'page' && 'mt-4',
        )}>
        {title}
    </div>
    {#if description}
        <p class="text-muted-foreground mt-1 max-w-sm text-sm">{description}</p>
    {/if}
    {#if action}
        <div class={size === 'page' ? 'mt-6' : 'mt-4'}>
            {@render action()}
        </div>
    {/if}
</div>
