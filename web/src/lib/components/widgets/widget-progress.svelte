<script lang="ts">
    import { Progress } from '$lib/components/ui/progress'
    import type { ProgressElement } from '$lib/widgets/schema'

    type Props = { element: ProgressElement }
    let { element }: Props = $props()

    let percent = $derived(Math.round((element.value / element.max) * 100))
</script>

<div class="flex flex-col gap-2">
    <div class="flex items-baseline justify-between gap-3 text-sm">
        <span class="font-medium">{element.label}</span>
        <span class="text-muted-foreground text-right tabular-nums"
            >{element.caption ?? `${percent}%`}</span>
    </div>
    <Progress value={element.value} max={element.max} class="bg-accent h-1.5" />
</div>
