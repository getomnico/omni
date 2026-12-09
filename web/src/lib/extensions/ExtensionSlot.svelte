<script lang="ts" generics="K extends ExtensionSlotName">
    import { extensions as registeredExtensions } from './registry'
    import type { ExtensionSlotName, ExtensionSlotProps, OmniExtension } from './types'

    interface Props {
        name: K
        props: Omit<ExtensionSlotProps[K], 'extensionData'>
        /** Data each extension loaded for this page, keyed by extension id. */
        extensionData?: Record<string, unknown>
        extensions?: OmniExtension[]
    }

    let { name, props, extensionData = {}, extensions = registeredExtensions }: Props = $props()

    let fills = $derived(
        extensions.flatMap((ext) => {
            const component = ext.slots?.[name]
            return component ? [{ id: ext.id, component }] : []
        }),
    )
</script>

{#each fills as fill (fill.id)}
    <fill.component {...props as ExtensionSlotProps[K]} extensionData={extensionData[fill.id]} />
{/each}
