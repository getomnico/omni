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

<div
    bind:this={ref}
    data-slot="alert-dialog-header"
    class={cn('flex shrink-0 flex-col gap-1 text-left', className)}
    {...restProps}
>
    {@render children?.()}
</div>
