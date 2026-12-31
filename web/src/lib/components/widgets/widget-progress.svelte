<script lang="ts">
    import { Progress } from '$lib/components/ui/progress'
    import type { ProgressElement } from '$lib/widgets/schema'

    type Props = { element: ProgressElement }
    let { element }: Props = $props()

    let percent = $derived(Math.round((element.value / element.max) * 100))
</script>

<div class="flex flex-col gap-1.5">
    <div class="flex items-baseline justify-between gap-3 text-sm">
        <span>{element.label}</span>
        <span class="text-muted-foreground tabular-nums">{element.caption ?? `${percent}%`}</span>
    </div>
    <Progress value={element.value} max={element.max} class="h-2" />
</div>
