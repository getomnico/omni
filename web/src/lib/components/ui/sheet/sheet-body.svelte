<script lang="ts">
    import type { HTMLAttributes } from 'svelte/elements'
    import { cn, type WithElementRef } from '$lib/utils.js'

    let {
        ref = $bindable(null),
        class: className,
        children,
        ...restProps
    }: WithElementRef<HTMLAttributes<HTMLDivElement>> = $props()
</script>

<div bind:this={ref} data-slot="sheet-body" class={cn('min-h-0 flex-1 space-y-8 overflow-y-auto p-6', className)} {...restProps}>
    {@render children?.()}
</div>
