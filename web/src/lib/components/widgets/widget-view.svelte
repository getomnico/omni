<script lang="ts">
    import ArtifactInline from '$lib/components/artifacts/artifact-inline.svelte'
    import { Skeleton } from '$lib/components/ui/skeleton'
    import type { ToolMessageContent } from '$lib/types/message'
    import { parseWidgetResult, parseWidgetSpec } from '$lib/widgets/schema'
    import WidgetElements from './widget-elements.svelte'

    type Props = { message: ToolMessageContent }
    let { message }: Props = $props()

    let result = $derived(parseWidgetResult(message))
    let spec = $derived(result?.kind === 'elements' ? parseWidgetSpec(message.toolUse.input) : null)
</script>

<div class="not-prose @container">
    {#if message.status === 'running'}
        <Skeleton class="h-40 w-full rounded-xl" />
    {:else if result?.kind === 'component'}
        <ArtifactInline artifact={{ ...result.artifact, key: message.toolUse.id }} />
    {:else if spec}
        <div
            class="bg-card text-card-foreground flex flex-col gap-6 rounded-xl border p-4 @lg:gap-8 @lg:p-6">
            <WidgetElements elements={spec.elements} widgetId={message.toolUse.id} />
        </div>
    {/if}
</div>
