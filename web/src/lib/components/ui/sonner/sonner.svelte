<script lang="ts">
    import { Toaster as Sonner, type ToasterProps as SonnerProps } from 'svelte-sonner'
    import { themeStore } from '$lib/themes/store.svelte'

    let { ...restProps }: SonnerProps = $props()
</script>

<Sonner
    theme={themeStore.current.colorScheme}
    position="bottom-right"
    offset="1.5rem"
    gap={8}
    duration={4000}
    class="toaster group"
    toastOptions={{
        classes: {
            toast: 'flex! w-80! items-center! gap-3! rounded-lg! border! border-border! bg-popover! p-4! text-sm! text-popover-foreground! shadow-md!',
            icon: 'size-4!',
            success: '[&_[data-icon]]:text-success-foreground',
            error: '[&_[data-icon]]:text-danger-foreground',
            description: 'text-muted-foreground!',
            actionButton: 'h-8! rounded-md! bg-primary! px-3! text-primary-foreground!',
        },
    }}
    style="--normal-bg: var(--popover); --normal-text: var(--popover-foreground); --normal-border: var(--border); --width: 20rem;"
    {...restProps} />
