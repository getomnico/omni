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
    import ExtensionSlot from '$lib/extensions/ExtensionSlot.svelte'
    import { page } from '$app/state'
    import type { Snippet } from 'svelte'

    interface Props {
        email: string
        isAdmin: boolean
        header: Snippet
        children: Snippet
        notice?: Snippet
        contentRef?: HTMLElement | null
    }

    let { email, isAdmin, header, children, notice, contentRef = $bindable(null) }: Props = $props()

    const extensionData = $derived(
        (page.data as { extensionData?: Record<string, unknown> }).extensionData ?? {},
    )
</script>

<Sidebar collapsible="offcanvas" variant="sidebar">
    <SidebarHeader class="h-14 flex-row items-center justify-between px-6 py-0">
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
    <SidebarContent bind:ref={contentRef} class="gap-0 px-3">
        {@render children()}
    </SidebarContent>
    <SidebarFooter class="p-3">
        {@render notice?.()}
        <ExtensionSlot name="sidebar.footer" props={{ isAdmin }} {extensionData} />
        <SidebarUserMenu {email} {isAdmin} />
    </SidebarFooter>
</Sidebar>
