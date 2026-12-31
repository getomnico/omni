<script lang="ts">
    import { Building2, Users } from '@lucide/svelte'
    import { cn } from '$lib/utils'

    let { kind = 'group', class: className }: { kind?: 'group' | 'unit'; class?: string } = $props()

    const Icon = $derived(kind === 'unit' ? Building2 : Users)
</script>

<span
    data-slot="unit-tile"
    class={cn(
        'bg-accent text-muted-foreground inline-flex size-6 shrink-0 items-center justify-center rounded-md',
        className,
    )}>
    <Icon class="size-4" aria-hidden="true" />
</span>
