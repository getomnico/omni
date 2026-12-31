<script lang="ts">
    import type { Snippet } from 'svelte'
    import { cn } from '$lib/utils'

    let {
        label,
        class: className,
        children,
    }: { label?: string; class?: string; children: Snippet } = $props()
</script>

<ul
    data-slot="list"
    aria-label={label}
    class={cn('divide-border border-border divide-y border-y', className)}>
    {@render children()}
</ul>
