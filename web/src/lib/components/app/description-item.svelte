<script lang="ts">
    import type { Snippet } from 'svelte'

    let { label, children }: { label: string; children: Snippet } = $props()
</script>

<dt class="text-muted-foreground">{label}</dt>
<dd class="col-span-2 flex min-w-0 items-center gap-1.5">{@render children()}</dd>
