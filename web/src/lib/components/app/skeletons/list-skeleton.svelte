<script lang="ts">
    import { Skeleton } from '$lib/components/ui/skeleton'
    import { cn } from '$lib/utils'

    let { rows = 5, class: className }: { rows?: number; class?: string } = $props()
</script>

<div
    role="status"
    aria-label="Loading"
    class={cn('divide-border border-border divide-y border-y', className)}>
    {#each [...Array(rows).keys()] as i (i)}
        <div class="flex min-h-14 items-center gap-3 px-2 py-3">
            <Skeleton class="size-5 rounded-sm" />
            <div class="flex flex-col gap-1.5">
                <Skeleton class="h-4 w-40" />
                <Skeleton class="h-3 w-64" />
            </div>
        </div>
    {/each}
</div>
