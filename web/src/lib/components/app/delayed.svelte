<script lang="ts">
    import type { Snippet } from 'svelte'

    // Loading placeholders appear only after a short wait, so fast loads
    // don't flash a skeleton.
    let { ms = 150, children }: { ms?: number; children: Snippet } = $props()

    let visible = $state(false)

    $effect(() => {
        const timer = setTimeout(() => (visible = true), ms)
        return () => clearTimeout(timer)
    })
</script>

{#if visible}
    {@render children()}
{/if}
