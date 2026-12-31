<script lang="ts">
    import { themeStore } from '$lib/themes/store.svelte'

    type Props = {
        text: string
    }

    let { text }: Props = $props()
</script>

<span data-testid="thinking-indicator" class="flex items-center gap-1.5">
    <img
        src={themeStore.current.omniLogoLight}
        alt="Thinking"
        class="omni-logo-light thinking-logo !m-0 rounded opacity-60"
        width="20"
        height="20" />
    <img
        src={themeStore.current.omniLogoDark}
        alt="Thinking"
        class="omni-logo-dark thinking-logo !m-0 rounded opacity-60"
        width="20"
        height="20" />
    <span class="text-muted-foreground text-shimmer text-sm">{text}...</span>
</span>
