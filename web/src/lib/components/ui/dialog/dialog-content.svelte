<script lang="ts">
    import { Dialog as DialogPrimitive } from 'bits-ui'
    import XIcon from '@lucide/svelte/icons/x'
    import type { Snippet } from 'svelte'
    import * as Dialog from './index.js'
    import { cn, type WithoutChildrenOrChild } from '$lib/utils.js'

    type DialogSize = 'sm' | 'md' | 'lg'

    const sizeClasses: Record<DialogSize, string> = {
        sm: 'sm:max-w-md',
        md: 'sm:max-w-lg',
        lg: 'sm:max-w-2xl',
    }

    let {
        ref = $bindable(null),
        class: className,
        portalProps,
        children,
        showCloseButton = false,
        size = 'md',
        ...restProps
    }: WithoutChildrenOrChild<DialogPrimitive.ContentProps> & {
        portalProps?: DialogPrimitive.PortalProps
        children: Snippet
        showCloseButton?: boolean
        size?: DialogSize
    } = $props()
</script>

<Dialog.Portal {...portalProps}>
    <Dialog.Overlay />
    <DialogPrimitive.Content
        bind:ref
        data-slot="dialog-content"
        class={cn(
            'bg-popover text-popover-foreground data-[state=open]:animate-in data-[state=closed]:animate-out data-[state=closed]:fade-out-0 data-[state=open]:fade-in-0 data-[state=closed]:zoom-out-95 data-[state=open]:zoom-in-95 fixed top-[50%] left-[50%] z-50 flex max-h-[80vh] w-full max-w-[calc(100%-2rem)] translate-x-[-50%] translate-y-[-50%] flex-col gap-4 overflow-y-auto rounded-xl border p-6 shadow-lg duration-150',
            sizeClasses[size],
            className,
        )}
        {...restProps}
    >
        {@render children?.()}
        {#if showCloseButton}
            <DialogPrimitive.Close
                class="text-muted-foreground hover:bg-accent hover:text-foreground focus-visible:ring-ring focus-visible:ring-offset-background absolute top-4 right-4 inline-flex size-8 cursor-pointer items-center justify-center rounded-md transition-colors duration-150 outline-none focus-visible:ring-2 focus-visible:ring-offset-2 disabled:pointer-events-none [&_svg]:pointer-events-none [&_svg]:shrink-0 [&_svg:not([class*='size-'])]:size-4"
            >
                <XIcon />
                <span class="sr-only">Close</span>
            </DialogPrimitive.Close>
        {/if}
    </DialogPrimitive.Content>
</Dialog.Portal>
