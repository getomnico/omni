<script lang="ts">
    import { AlertDialog as AlertDialogPrimitive } from 'bits-ui'
    import AlertDialogOverlay from './alert-dialog-overlay.svelte'
    import { cn, type WithoutChild, type WithoutChildrenOrChild } from '$lib/utils.js'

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
        size = 'sm',
        ...restProps
    }: WithoutChild<AlertDialogPrimitive.ContentProps> & {
        portalProps?: WithoutChildrenOrChild<AlertDialogPrimitive.PortalProps>
        size?: DialogSize
    } = $props()
</script>

<AlertDialogPrimitive.Portal {...portalProps}>
    <AlertDialogOverlay />
    <AlertDialogPrimitive.Content
        bind:ref
        data-slot="alert-dialog-content"
        class={cn(
            'bg-popover text-popover-foreground data-[state=open]:animate-in data-[state=closed]:animate-out data-[state=closed]:fade-out-0 data-[state=open]:fade-in-0 data-[state=closed]:zoom-out-95 data-[state=open]:zoom-in-95 fixed top-[50%] left-[50%] z-50 flex max-h-[80vh] w-full max-w-[calc(100%-2rem)] translate-x-[-50%] translate-y-[-50%] flex-col gap-4 overflow-y-auto rounded-xl border p-6 shadow-lg duration-150',
            sizeClasses[size],
            className,
        )}
        {...restProps}
    />
</AlertDialogPrimitive.Portal>
