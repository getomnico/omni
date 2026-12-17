<script lang="ts">
    import { cn } from '$lib/utils'

    let {
        label,
        value,
        class: className,
    }: { label: string; value: string; class?: string } = $props()
</script>

<div data-slot="stat-tile" class={cn('border-border bg-card rounded-xl border p-4', className)}>
    <div class="text-muted-foreground text-sm">{label}</div>
    <div class="mt-1 text-2xl font-semibold tracking-tight tabular-nums">{value}</div>
</div>
