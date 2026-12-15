<script lang="ts">
    import { SourceLogo } from '$lib/components/app'
    import { connectorFallbackIcon, connectorIcon } from '$lib/connectors/icons'

    let { connectorId }: { connectorId: string | null } = $props()

    const logo = $derived(connectorId ? connectorIcon(connectorId) : null)
    const Fallback = $derived(connectorFallbackIcon(connectorId))
</script>

{#if logo}
    <SourceLogo src={logo} />
{:else}
    <Fallback class="text-muted-foreground size-5" />
{/if}
