<script lang="ts">
    import { badgeVariants } from './index.js'
    import type { HTMLAttributes } from 'svelte/elements'
    import { cn, type WithElementRef } from '$lib/utils.js'

    let {
        ref = $bindable(null),
        class: className,
        children,
        ...restProps
    }: WithElementRef<HTMLAttributes<HTMLSpanElement>> = $props()
</script>

<span bind:this={ref} data-slot="badge" class={cn(badgeVariants(), className)} {...restProps}>
    {@render children?.()}
</span>
