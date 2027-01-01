<script lang="ts">
    import { ChevronDown } from '@lucide/svelte'
    import * as Collapsible from '$lib/components/ui/collapsible'
    import { cn } from '$lib/utils'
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
        <!-- The widget sits inside `not-prose`, which switches off nested `prose` styles too. -->
        <div
            class="[&_a]:text-link text-sm leading-6 [&_:first-child]:mt-0 [&_:is(h1,h2,h3,h4)]:mt-4 [&_:is(h1,h2,h3,h4)]:font-semibold [&_:last-child]:mb-0 [&_a]:hover:underline [&_li]:my-1 [&_ol]:my-3 [&_ol]:list-decimal [&_ol]:pl-5 [&_p]:my-3 [&_ul]:my-3 [&_ul]:list-disc [&_ul]:pl-5">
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
        <Collapsible.Root
            open={element.open}
            class={cn(
                'group/section',
                i > 0 && 'border-t',
                i > 0 && elements[i - 1].type === 'section' && '-mt-6 @lg:-mt-8',
                i === 0 && '-mt-3',
                i === elements.length - 1 && '-mb-3',
            )}>
            <Collapsible.Trigger
                class="focus-visible:ring-ring flex w-full cursor-pointer items-center justify-between gap-3 rounded-md py-3 text-left text-sm font-medium outline-none focus-visible:ring-2">
                {element.title}
                <ChevronDown
                    class="text-muted-foreground size-4 shrink-0 transition-transform group-data-[state=open]/section:rotate-180" />
            </Collapsible.Trigger>
            <Collapsible.Content class="flex flex-col gap-6 pt-2 pb-6">
                <WidgetElements elements={element.elements} {widgetId} />
            </Collapsible.Content>
        </Collapsible.Root>
    {:else if element.type === 'form'}
        <WidgetForm {element} {widgetId} />
    {/if}
{/each}
