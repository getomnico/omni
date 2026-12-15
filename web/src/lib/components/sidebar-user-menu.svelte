<script lang="ts">
    import { goto } from '$app/navigation'
    import * as DropdownMenu from '$lib/components/ui/dropdown-menu/index.js'
    import * as Avatar from '$lib/components/ui/avatar'
    import { themeStore } from '$lib/themes/store.svelte'
    import type { ThemePreference } from '$lib/preferences/user-preferences'
    import { Check, ChevronsUpDown, LogOut, Monitor, Moon, Settings, Sun } from '@lucide/svelte'
    import type { Component } from 'svelte'

    interface Props {
        email: string
        isAdmin?: boolean
    }

    let { email, isAdmin = false }: Props = $props()

    const themeOptions: Array<{ value: ThemePreference; label: string; icon: Component }> = [
        { value: 'light', label: 'Light', icon: Sun },
        { value: 'dark', label: 'Dark', icon: Moon },
        { value: 'system', label: 'System', icon: Monitor },
    ]

    async function logout() {
        await fetch('/logout', {
            method: 'POST',
        })
        window.location.href = '/login'
    }
</script>

<DropdownMenu.Root>
    <DropdownMenu.Trigger>
        {#snippet child({ props })}
            <button
                type="button"
                class="hover:bg-sidebar-accent focus-visible:ring-sidebar-ring flex w-full cursor-pointer items-center gap-2 rounded-md px-2 py-1.5 text-left outline-hidden transition-colors duration-150 focus-visible:ring-2"
                {...props}>
                <Avatar.Root class="size-7">
                    <Avatar.Fallback class="bg-primary text-primary-foreground text-xs"
                        >{email.slice(0, 2).toLocaleUpperCase()}</Avatar.Fallback>
                </Avatar.Root>
                <div class="flex min-w-0 flex-1 flex-col">
                    <span class="truncate text-sm font-medium">{email}</span>
                    {#if isAdmin}
                        <span class="text-muted-foreground text-xs">Admin</span>
                    {/if}
                </div>
                <ChevronsUpDown class="text-faint-foreground size-4 shrink-0" />
            </button>
        {/snippet}
    </DropdownMenu.Trigger>
    <DropdownMenu.Content side="top" align="start" class="w-(--bits-dropdown-menu-anchor-width)">
        <DropdownMenu.Item
            class="cursor-pointer"
            onclick={() => goto(isAdmin ? '/admin/settings' : '/settings/profile')}>
            <Settings class="size-4" />
            <span>Settings</span>
        </DropdownMenu.Item>
        <DropdownMenu.Separator />
        <DropdownMenu.Label>Theme</DropdownMenu.Label>
        {#each themeOptions as option (option.value)}
            <DropdownMenu.Item class="cursor-pointer" onclick={() => themeStore.set(option.value)}>
                <option.icon class="size-4" />
                <span>{option.label}</span>
                {#if themeStore.preference === option.value}
                    <Check class="ml-auto size-4" />
                {/if}
            </DropdownMenu.Item>
        {/each}
        <DropdownMenu.Separator />
        <DropdownMenu.Item onclick={logout} class="cursor-pointer">
            <LogOut class="size-4" />
            <span>Sign out</span>
        </DropdownMenu.Item>
    </DropdownMenu.Content>
</DropdownMenu.Root>
