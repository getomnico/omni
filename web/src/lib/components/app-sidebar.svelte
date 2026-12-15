<script lang="ts">
    import {
        Sidebar,
        SidebarContent,
        SidebarFooter,
        SidebarHeader,
        SidebarTrigger,
    } from '$lib/components/ui/sidebar/index.js'
    import * as Tooltip from '$lib/components/ui/tooltip/index.js'
    import SidebarUserMenu from '$lib/components/sidebar-user-menu.svelte'
    import type { Snippet } from 'svelte'

    interface Props {
        email: string
        isAdmin: boolean
        header: Snippet
        children: Snippet
        contentRef?: HTMLDivElement | null
        onContentScroll?: () => void
    }

    let {
        email,
        isAdmin,
        header,
        children,
        contentRef = $bindable(null),
        onContentScroll,
    }: Props = $props()
</script>

<Sidebar collapsible="offcanvas" variant="sidebar">
    <SidebarHeader class="h-14 flex-row items-center justify-between px-3 py-0">
        {@render header()}
        <Tooltip.Root>
            <Tooltip.Trigger>
                {#snippet child({ props })}
                    <SidebarTrigger
                        {...props}
                        class="text-muted-foreground size-8 cursor-pointer" />
                {/snippet}
            </Tooltip.Trigger>
            <Tooltip.Content>Collapse sidebar</Tooltip.Content>
        </Tooltip.Root>
    </SidebarHeader>
    <SidebarContent bind:ref={contentRef} onscroll={onContentScroll} class="gap-0 px-2">
        {@render children()}
    </SidebarContent>
    <SidebarFooter class="p-2">
        <SidebarUserMenu {email} {isAdmin} />
    </SidebarFooter>
</Sidebar>
