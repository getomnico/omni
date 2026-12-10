<script lang="ts">
    import * as Sidebar from '$lib/components/ui/sidebar'
    import SidebarNavigationClose from '$lib/components/sidebar-navigation-close.svelte'
    import SidebarUserMenu from '$lib/components/sidebar-user-menu.svelte'
    import Button from '$lib/components/ui/button/button.svelte'
    import type { AdminNavItem } from '$lib/extensions/types'
    import { cn } from '$lib/utils'
    import { page } from '$app/state'
    import { ArrowLeft } from '@lucide/svelte'
    import type { Snippet } from 'svelte'

    interface Props {
        title: string
        navItems: AdminNavItem[]
        email: string
        isAdmin: boolean
        memoryEnabled: boolean
        children: Snippet
    }

    let { title, navItems, email, isAdmin, memoryEnabled, children }: Props = $props()
</script>

<Sidebar.Provider>
    <SidebarNavigationClose />
    <Sidebar.Root variant="floating" collapsible="offcanvas" class="h-svh shrink-0 border-r">
        <Sidebar.Header class="flex justify-start">
            <Button
                variant="ghost"
                href="/"
                class="text-muted-foreground flex w-fit cursor-pointer justify-start text-sm">
                <ArrowLeft class="h-4 w-4" />
                Back
            </Button>
        </Sidebar.Header>
        <Sidebar.Content>
            <Sidebar.Group>
                <Sidebar.GroupLabel>Account</Sidebar.GroupLabel>
                <Sidebar.GroupContent>
                    <Sidebar.Menu>
                        {#each navItems as item (item.id)}
                            <Sidebar.MenuItem>
                                <Sidebar.MenuButton
                                    class={cn(
                                        page.url.pathname === item.href &&
                                            'bg-sidebar-accent text-sidebar-accent-foreground',
                                    )}>
                                    {#snippet child({ props })}
                                        <a href={item.href} {...props}>
                                            <item.icon class="h-4 w-4" />
                                            <span>{item.label}</span>
                                        </a>
                                    {/snippet}
                                </Sidebar.MenuButton>
                            </Sidebar.MenuItem>
                        {/each}
                    </Sidebar.Menu>
                </Sidebar.GroupContent>
            </Sidebar.Group>
        </Sidebar.Content>
        <Sidebar.Footer>
            <SidebarUserMenu {email} {isAdmin} {memoryEnabled} />
        </Sidebar.Footer>
    </Sidebar.Root>

    <!-- Main content area -->
    <div class="flex max-h-[100svh] min-h-screen w-full min-w-0 flex-col">
        <header
            class="bg-background sticky top-0 z-50 flex h-14 items-center border-b px-4 md:hidden">
            <Sidebar.Trigger class="size-11 cursor-pointer" />
            <span class="ml-2 text-sm font-medium">{title}</span>
        </header>
        <main class="min-h-0 min-w-0 flex-1 overflow-y-auto">
            {@render children()}
        </main>
    </div>
</Sidebar.Provider>
