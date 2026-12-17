<script lang="ts">
    import { SidebarTrigger, useSidebar } from '$lib/components/ui/sidebar/index.js'

    interface Props {
        /** Chat pages carry the toggle in their own TopBar, so no bar or floating button. */
        inline?: boolean
    }

    let { inline = false }: Props = $props()

    const sidebar = useSidebar()
    const visible = $derived(sidebar.state === 'collapsed' && !sidebar.isMobile)
</script>

{#if visible}
    {#if inline}
        <!-- The header row is inset by px-6; pull the button out to the same corner offset as the
             floating one on other pages and give the width back so the title does not move. -->
        <SidebarTrigger class="text-muted-foreground mr-3 -ml-3 size-8 shrink-0 cursor-pointer" />
    {:else}
        <!-- Level with the sidebar's logo row; below lg it would overlap the page container,
             so there it gets a bar of its own. -->
        <SidebarTrigger
            class="text-muted-foreground absolute top-3 left-3 z-20 hidden size-8 cursor-pointer lg:inline-flex" />
        <div class="flex h-14 shrink-0 items-center px-4 lg:hidden">
            <SidebarTrigger class="text-muted-foreground size-8 cursor-pointer" />
        </div>
    {/if}
{/if}
