<script lang="ts">
    import { Skeleton } from '$lib/components/ui/skeleton'
    import { cn } from '$lib/utils'

    let { class: className }: { class?: string } = $props()

    const widths = ['w-full', 'w-11/12', 'w-4/5', 'w-2/3']
</script>

<div role="status" aria-label="Loading" class={cn('flex flex-col gap-3', className)}>
    {#each widths as width (width)}
        <Skeleton class={cn('h-4', width)} />
    {/each}
</div>
