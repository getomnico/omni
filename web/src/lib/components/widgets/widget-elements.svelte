<script lang="ts">
    import { ChevronDown } from '@lucide/svelte'
    import * as Collapsible from '$lib/components/ui/collapsible'
    import MarkdownMessage from '$lib/components/markdown-message.svelte'
    import type { SectionChild, WidgetElement } from '$lib/widgets/schema'
    import WidgetElements from './widget-elements.svelte'
    import WidgetMetrics from './widget-metrics.svelte'
    import WidgetChart from './widget-chart.svelte'
    import WidgetTable from './widget-table.svelte'
    import WidgetProgress from './widget-progress.svelte'
    import WidgetFiles from './widget-files.svelte'
    import WidgetButtons from './widget-buttons.svelte'
    import WidgetForm from './widget-form.svelte'

    type Props = { elements: Array<WidgetElement | SectionChild>; widgetId: string }
    let { elements, widgetId }: Props = $props()
</script>

{#each elements as element, i (i)}
    {#if element.type === 'text'}
        <div class="prose prose-sm dark:prose-invert max-w-none [&_p]:my-1">
            <MarkdownMessage content={element.markdown} />
        </div>
    {:else if element.type === 'metrics'}
        <WidgetMetrics {element} />
    {:else if element.type === 'chart'}
        <WidgetChart {element} />
    {:else if element.type === 'table'}
        <WidgetTable {element} />
    {:else if element.type === 'progress'}
        <WidgetProgress {element} />
    {:else if element.type === 'files'}
        <WidgetFiles {element} />
    {:else if element.type === 'buttons'}
        <WidgetButtons {element} />
    {:else if element.type === 'section'}
        <Collapsible.Root open={element.open} class="group/section rounded-lg border">
            <Collapsible.Trigger
                class="hover:bg-accent/50 flex w-full cursor-pointer items-center justify-between gap-3 rounded-lg px-3.5 py-2.5 text-left text-sm font-medium">
                {element.title}
                <ChevronDown
                    class="text-muted-foreground size-4 transition-transform group-data-[state=open]/section:rotate-180" />
            </Collapsible.Trigger>
            <Collapsible.Content class="flex flex-col gap-4 px-3.5 pt-1 pb-3.5">
                <WidgetElements elements={element.elements} {widgetId} />
            </Collapsible.Content>
        </Collapsible.Root>
    {:else if element.type === 'form'}
        <WidgetForm {element} {widgetId} />
    {/if}
{/each}
