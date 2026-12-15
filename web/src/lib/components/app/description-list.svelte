<script lang="ts">
    import type { Snippet } from 'svelte'
    import { cn } from '$lib/utils'

    let { class: className, children }: { class?: string; children: Snippet } = $props()
</script>

<dl class={cn('grid grid-cols-3 gap-x-4 gap-y-3 text-sm', className)}>
    {@render children()}
</dl>
