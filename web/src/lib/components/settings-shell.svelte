<script lang="ts">
    import * as Sidebar from '$lib/components/ui/sidebar'
    import CommandPalette from '$lib/components/command-palette.svelte'
    import AppSidebar from '$lib/components/app-sidebar.svelte'
    import SidebarCollapsedToggle from '$lib/components/sidebar-collapsed-toggle.svelte'
    import SidebarNavigationClose from '$lib/components/sidebar-navigation-close.svelte'
    import { SettingsTabs, provideSettingsTabs, type SettingsTab } from '$lib/components/app'
    import { extensions } from '$lib/extensions/registry'
    import {
        buildAdminNav,
        isWithin,
        navPreloadData,
        toAdminMenu,
        type AdminNavEntry,
    } from '$lib/extensions/admin-nav'
    import type { AdminNavItem } from '$lib/extensions/types'
    import { page } from '$app/state'
    import {
        ArrowLeft,
        Bot,
        Brain,
        Cable,
        ChartColumn,
        Clock,
        Cpu,
        FileText,
        Laptop,
        LockKeyhole,
        Mail,
        Plug,
        Shield,
        User,
        Users,
    } from '@lucide/svelte'
    import { onMount, type Snippet } from 'svelte'
    import { lastAppPage } from '$lib/utils/last-app-page'
    import { trackVisualViewportHeight } from '$lib/viewport'

    interface Props {
        title: string
        email: string
        isAdmin: boolean
        doclingEnabled: boolean
        agentsEnabled: boolean
        children: Snippet
    }

    let { title, email, isAdmin, doclingEnabled, agentsEnabled, children }: Props = $props()

    const personalNavItems = $derived<AdminNavItem[]>([
        { id: 'profile', href: '/settings/profile', label: 'Profile', icon: User },
        { id: 'security', href: '/settings/security', label: 'Security', icon: LockKeyhole },
        {
            id: 'my-integrations',
            href: '/settings/integrations',
            label: 'Connections',
            icon: Plug,
        },
        { id: 'my-memories', href: '/settings/memory', label: 'Memory', icon: Brain },
        { id: 'my-usage', href: '/settings/usage', label: 'Usage', icon: ChartColumn },
        {
            id: 'desktop-devices',
            href: '/settings/devices',
            label: 'Desktop devices',
            icon: Laptop,
        },
    ])

    const coreAdminNavItems = $derived<AdminNavItem[]>([
        {
            id: 'user-management',
            href: '/admin/settings/user-management',
            label: 'Users',
            tabLabel: 'Users',
            icon: Users,
        },
        {
            id: 'integrations',
            href: '/admin/settings/integrations',
            label: 'Sources',
            tabLabel: 'Sources',
            icon: Cable,
        },
        {
            id: 'oauth-apps',
            href: '/admin/settings/integrations?tab=oauth',
            label: 'OAuth apps',
            icon: Cable,
            parent: 'integrations',
        },
        {
            id: 'mcp-sources',
            href: '/admin/settings/integrations?tab=mcp',
            label: 'MCP servers',
            icon: Cable,
            parent: 'integrations',
        },
        {
            id: 'llm',
            href: '/admin/settings/llm',
            label: 'AI providers',
            tabLabel: 'Models',
            icon: Cpu,
        },
        {
            id: 'embeddings',
            href: '/admin/settings/embeddings',
            label: 'Embeddings',
            icon: Cpu,
            parent: 'llm',
        },
        {
            id: 'web-search',
            href: '/admin/settings/web-search',
            label: 'Web search',
            icon: Cpu,
            parent: 'llm',
        },
        {
            id: 'authentication',
            href: '/admin/settings/authentication',
            label: 'Authentication',
            icon: Shield,
        },
        { id: 'email', href: '/admin/settings/email', label: 'Email', icon: Mail },
        ...(doclingEnabled
            ? [
                  {
                      id: 'document-conversion',
                      href: '/admin/settings/document-conversion',
                      label: 'Document conversion',
                      icon: FileText,
                  },
              ]
            : []),
        { id: 'memory', href: '/admin/settings/memory', label: 'Memory', icon: Brain },
        {
            id: 'scheduled-tasks',
            href: '/admin/settings/scheduled-tasks',
            label: 'Scheduled tasks',
            icon: Clock,
        },
        ...(agentsEnabled
            ? [{ id: 'agents', href: '/admin/settings/agents', label: 'Org agents', icon: Bot }]
            : []),
    ])

    const coreAdminIds = $derived(new Set(coreAdminNavItems.map((item) => item.id)))
    const fullAdminMenu = $derived(toAdminMenu(buildAdminNav(coreAdminNavItems, extensions)))
    const adminMenu = $derived(fullAdminMenu.filter((entry) => coreAdminIds.has(entry.item.id)))
    // Extensions only add to the Enterprise group, never to Personal or Admin.
    const enterpriseMenu = $derived(
        fullAdminMenu.filter((entry) => !coreAdminIds.has(entry.item.id)),
    )

    const sections = $derived([
        { label: 'Personal', entries: toAdminMenu(personalNavItems) },
        ...(isAdmin && adminMenu.length ? [{ label: 'Admin', entries: adminMenu }] : []),
        ...(isAdmin && enterpriseMenu.length
            ? [{ label: 'Enterprise', entries: enterpriseMenu }]
            : []),
    ])

    const isActive = (entry: AdminNavEntry) =>
        [entry.item, ...entry.tabs].some((item) => isWithin(page.url.pathname, item))

    const tabParam = (tab: AdminNavItem) => new URL(tab.href, page.url).searchParams.get('tab')

    // Query-string tabs only show on their parent page itself, not on its sub-pages.
    const activeTabs = $derived.by(() => {
        const tabs = sections.flatMap((section) => section.entries).find(isActive)?.tabs ?? []
        const hasQueryTabs = tabs.some((tab) => tabParam(tab))
        return hasQueryTabs && page.url.pathname !== tabs[0].href ? [] : tabs
    })

    const isCurrentTab = (tab: AdminNavItem) => {
        const wanted = tabParam(tab)
        if (wanted) return page.url.searchParams.get('tab') === wanted
        const ownsQueryTabs = activeTabs.some((t) => tabParam(t))
        return ownsQueryTabs ? !page.url.searchParams.get('tab') : isWithin(page.url.pathname, tab)
    }

    const tabs = $derived<SettingsTab[]>(
        activeTabs.map((tab) => ({
            label: tab.tabLabel ?? tab.label,
            href: tab.href,
            active: isCurrentTab(tab),
            preloadData: navPreloadData(tab, extensions),
        })),
    )

    let paletteOpen = $state(false)

    // Read after mount: the last app page lives in sessionStorage, which the server can't see.
    let backHref = $state('/')
    onMount(() => {
        backHref = lastAppPage()
        return trackVisualViewportHeight()
    })

    const sectionTabs = provideSettingsTabs(() => tabs)
</script>

<!-- One fixed-height shell whose content scrolls inside it: a page taller than the
     viewport would scroll the document too, and drag the header out of view. -->
<Sidebar.Provider class="h-app min-h-0 overflow-hidden">
    <SidebarNavigationClose />
    <CommandPalette bind:open={paletteOpen} {isAdmin} />
    <AppSidebar {email} {isAdmin}>
        {#snippet header()}
            <!-- eslint-disable svelte/no-navigation-without-resolve -- a path the app layout recorded -->
            <a
                href={backHref}
                aria-label="Back to Omni"
                class="focus-visible:ring-sidebar-ring flex items-center gap-2 rounded-md outline-hidden focus-visible:ring-2">
                <ArrowLeft class="size-4" />
                <span class="text-sm font-semibold">Settings</span>
            </a>
            <!-- eslint-enable svelte/no-navigation-without-resolve -->
        {/snippet}
        {#each sections as section (section.label)}
            <Sidebar.Group class="p-0">
                <Sidebar.GroupLabel class="mt-4 mb-1 first:mt-0"
                    >{section.label}</Sidebar.GroupLabel>
                <Sidebar.GroupContent>
                    <Sidebar.Menu>
                        {#each section.entries as entry (entry.item.id)}
                            <Sidebar.MenuItem>
                                <Sidebar.MenuButton isActive={isActive(entry)}>
                                    {#snippet child({ props })}
                                        <a
                                            href={entry.item.href}
                                            data-sveltekit-preload-data={navPreloadData(
                                                entry.item,
                                                extensions,
                                            )}
                                            {...props}
                                            aria-current={isActive(entry) ? 'page' : undefined}>
                                            <entry.item.icon />
                                            <span>{entry.item.label}</span>
                                        </a>
                                    {/snippet}
                                </Sidebar.MenuButton>
                            </Sidebar.MenuItem>
                        {/each}
                    </Sidebar.Menu>
                </Sidebar.GroupContent>
            </Sidebar.Group>
        {/each}
    </AppSidebar>

    <!-- Main content area -->
    <div class="relative flex h-full min-h-0 w-full min-w-0 flex-col">
        <header
            class="bg-background sticky top-0 z-50 flex h-14 shrink-0 items-center px-4 md:hidden">
            <Sidebar.Trigger class="size-11 cursor-pointer" />
            <span class="ml-2 text-sm font-medium">{title}</span>
        </header>
        <SidebarCollapsedToggle />
        <main class="flex min-h-0 min-w-0 flex-1 flex-col">
            <div class="min-h-0 flex-1 overflow-y-auto">
                {@render children()}
            </div>
            <!-- After children in the markup so a page's PageHeader has claimed the tabs before
                 this renders on the server; order-first puts it back above the page. -->
            {#if tabs.length && !sectionTabs.claimed}
                <div class="order-first mx-auto w-full max-w-5xl shrink-0 px-4 pt-8 md:px-6">
                    <SettingsTabs {tabs} label="{title} sections" />
                </div>
            {/if}
        </main>
    </div>
</Sidebar.Provider>
