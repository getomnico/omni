<script lang="ts">
    import type { Snippet } from 'svelte'
    import type { HTMLAttributes } from 'svelte/elements'
    import { cn } from '$lib/utils'

    export type PageWidth = 'narrow' | 'wide'

    interface Props extends HTMLAttributes<HTMLDivElement> {
        width?: PageWidth
        fill?: boolean
        children: Snippet
    }

    let { width = 'wide', fill = false, class: className, children, ...rest }: Props = $props()
</script>

<div
    data-slot="page-container"
    class={cn(
        'mx-auto w-full px-4 py-6 md:px-6 md:py-8',
        width === 'narrow' ? 'max-w-3xl' : 'max-w-5xl',
        fill && 'flex h-full flex-col',
        className,
    )}
    {...rest}>
    {@render children()}
</div>
