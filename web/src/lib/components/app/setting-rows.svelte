<script lang="ts">
    import type { Snippet } from 'svelte'
    import { cn } from '$lib/utils'

    let { class: className, children }: { class?: string; children: Snippet } = $props()
</script>

<div
    data-slot="setting-rows"
    class={cn('divide-border border-border divide-y border-y', className)}>
    {@render children()}
</div>
