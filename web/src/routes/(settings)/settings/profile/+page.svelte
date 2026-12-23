<script lang="ts">
    import { AUTO_MODEL_ID } from '$lib/model-selection'
    import { browser } from '$app/environment'
    import { enhance } from '$app/forms'
    import { invalidateAll } from '$app/navigation'
    import { ChevronDown, MessageSquare, Monitor, Moon, Search, Sun } from '@lucide/svelte'
    import { onMount, tick } from 'svelte'
    import { toast } from 'svelte-sonner'
    import { Button } from '$lib/components/ui/button'
    import * as Command from '$lib/components/ui/command/index.js'
    import * as Popover from '$lib/components/ui/popover/index.js'
    import * as Select from '$lib/components/ui/select/index.js'
    import * as Switch from '$lib/components/ui/switch/index.js'
    import * as ToggleGroup from '$lib/components/ui/toggle-group/index.js'
    import {
        PageContainer,
        PageHeader,
        Section,
        SettingRow,
        SettingRows,
    } from '$lib/components/app'
    import { getPreferredModelId, setPreferredModelId, userPreferences } from '$lib/preferences'
    import type { InputMode } from '$lib/components/user-input.svelte'
    import type { ThemePreference } from '$lib/preferences/user-preferences'
    import {
        notificationAvailability,
        notificationsEnabled,
        setNotificationsEnabled,
        type NotificationAvailability,
    } from '$lib/notifications/notifier'
    import { themeStore } from '$lib/themes/store.svelte'
    import { formatProviderName } from '$lib/utils/providers.js'
    import type { PageProps } from './$types'

    let { data }: PageProps = $props()

    const SYSTEM_DEFAULT = 'system-default'

    function timezoneOptions(): string[] {
        const supportedValuesOf = (
            Intl as unknown as {
                supportedValuesOf?: (key: 'timeZone') => string[]
            }
        ).supportedValuesOf
        const zones = supportedValuesOf ? supportedValuesOf('timeZone') : []
        const values = new Set<string>(zones)
        values.add(data.timezone)

        const detected = browser ? Intl.DateTimeFormat().resolvedOptions().timeZone : null
        if (detected) values.add(detected)

        return Array.from(values).sort((a, b) => a.localeCompare(b))
    }

    let timezone = $state(data.timezone)
    let timezoneOpen = $state(false)
    let timezoneTriggerRef = $state<HTMLButtonElement | null>(null)
    let timezoneForm = $state<HTMLFormElement | null>(null)
    let inputMode = $state<InputMode>(userPreferences.get('inputMode'))
    let preferredModelId = $state<string>(getPreferredModelId() ?? '')
    const timezones = $derived(timezoneOptions())
    const defaultModel = $derived(data.models.find((model) => model.isDefault))
    const groupedModels = $derived(
        Object.entries(
            data.models.reduce<Record<string, typeof data.models>>((groups, model) => {
                const provider = model.providerType
                groups[provider] ??= []
                groups[provider].push(model)
                return groups
            }, {}),
        ),
    )
    const preferredModel = $derived(
        preferredModelId ? data.models.find((model) => model.id === preferredModelId) : null,
    )
    const selectedModelLabel = $derived(
        preferredModelId === AUTO_MODEL_ID
            ? 'Auto'
            : (preferredModel?.displayName ??
                  (data.autoAvailable ? 'Auto' : (defaultModel?.displayName ?? 'System default'))),
    )
    const themeOptions: Array<{ value: ThemePreference; label: string; icon: typeof Sun }> = [
        { value: 'light', label: 'Light', icon: Sun },
        { value: 'dark', label: 'Dark', icon: Moon },
        { value: 'system', label: 'System', icon: Monitor },
    ]

    // Only the browser knows these, so the row renders once mounted.
    let notifications = $state<NotificationAvailability | null>(null)
    let notify = $state(false)
    onMount(() => {
        notifications = notificationAvailability()
        notify = notificationsEnabled()
    })

    const notificationDescriptions: Record<NotificationAvailability, string> = {
        ready: 'When Omni finishes in a chat you are not looking at. This device only.',
        ask: 'When Omni finishes in a chat you are not looking at. Your browser will ask to allow it.',
        blocked: 'Blocked by your browser. Allow notifications for this site to turn them on.',
        unsupported: "This browser can't show notifications for this site.",
    }

    async function saveNotifications(checked: boolean) {
        notify = await setNotificationsEnabled(checked)
        notifications = notificationAvailability()
        if (notify === checked) toast.success('Saved')
    }

    function pickTimezone(option: string) {
        timezone = option
        timezoneOpen = false
        void tick().then(() => {
            timezoneTriggerRef?.focus()
            timezoneForm?.requestSubmit()
        })
    }

    function saveInputMode(value: string) {
        if (!value) return
        inputMode = value as InputMode
        userPreferences.set('inputMode', inputMode)
        toast.success('Saved')
    }

    function savePreferredModel(value: string) {
        preferredModelId = value === SYSTEM_DEFAULT ? '' : value
        setPreferredModelId(preferredModelId || null)
        toast.success('Saved')
    }
</script>

<svelte:head>
    <title>Profile - Settings - Omni</title>
</svelte:head>

<PageContainer width="narrow">
    <PageHeader
        title="Profile"
        description="Your account and how Omni looks and behaves for you." />

    <div class="space-y-10">
        <Section title="Account">
            <SettingRows>
                <SettingRow label="Email">
                    <span class="text-sm">{data.user.email}</span>
                </SettingRow>
                <SettingRow label="Role">
                    <span class="text-sm capitalize">{data.user.role}</span>
                </SettingRow>
                <SettingRow label="Password and sign-in">
                    <Button variant="outline" size="sm" href="/settings/security">
                        Security settings
                    </Button>
                </SettingRow>
            </SettingRows>
        </Section>

        <Section title="Preferences" description="Changes save as you make them.">
            <SettingRows>
                <SettingRow
                    label="Timezone"
                    for="timezone"
                    description={data.timezoneSaved
                        ? 'Used for dates in chats and scheduled work.'
                        : "Your browser's timezone isn't saved yet. Omni uses UTC until you pick one."}>
                    <form
                        bind:this={timezoneForm}
                        method="POST"
                        action="?/saveTimezone"
                        use:enhance={() => {
                            return async ({ result, update }) => {
                                await update({ reset: false })
                                if (result.type === 'success') {
                                    toast.success('Saved')
                                    await invalidateAll()
                                } else if (result.type === 'failure') {
                                    timezone = data.timezone
                                    const error = result.data?.error
                                    toast.error(
                                        typeof error === 'string'
                                            ? error
                                            : "Couldn't save the timezone",
                                    )
                                }
                            }
                        }}>
                        <input type="hidden" name="timezone" value={timezone} />
                        <Popover.Root bind:open={timezoneOpen}>
                            <Popover.Trigger bind:ref={timezoneTriggerRef}>
                                {#snippet child({ props })}
                                    <Button
                                        {...props}
                                        id="timezone"
                                        variant="outline"
                                        class="min-w-40 justify-between font-normal"
                                        role="combobox"
                                        aria-expanded={timezoneOpen}>
                                        <span class="truncate">{timezone}</span>
                                        <ChevronDown class="text-muted-foreground" />
                                    </Button>
                                {/snippet}
                            </Popover.Trigger>
                            <Popover.Content class="w-72 p-0" align="end">
                                <Command.Root value={timezone}>
                                    <Command.Input placeholder="Search timezones" />
                                    <Command.List>
                                        <Command.Empty>No timezone found.</Command.Empty>
                                        <Command.Group value="timezones">
                                            {#each timezones as option (option)}
                                                <Command.Item
                                                    value={option}
                                                    onSelect={() => pickTimezone(option)}>
                                                    {option}
                                                </Command.Item>
                                            {/each}
                                        </Command.Group>
                                    </Command.List>
                                </Command.Root>
                            </Popover.Content>
                        </Popover.Root>
                    </form>
                </SettingRow>

                <SettingRow
                    label="Default input mode"
                    description="Whether the home input starts in chat or search.">
                    <ToggleGroup.Root
                        type="single"
                        value={inputMode}
                        onValueChange={saveInputMode}
                        aria-label="Default input mode">
                        <ToggleGroup.Item value="chat" class="gap-1.5 px-3">
                            <MessageSquare class="size-4" />
                            Chat
                        </ToggleGroup.Item>
                        <ToggleGroup.Item value="search" class="gap-1.5 px-3">
                            <Search class="size-4" />
                            Search
                        </ToggleGroup.Item>
                    </ToggleGroup.Root>
                </SettingRow>

                {#if data.models.length > 1}
                    <SettingRow
                        label="Preferred chat model"
                        for="preferred-model"
                        description={data.autoAvailable
                            ? 'Auto picks a model for each message.'
                            : 'The model new chats start with.'}>
                        <Select.Root
                            type="single"
                            value={preferredModelId || SYSTEM_DEFAULT}
                            onValueChange={savePreferredModel}>
                            <Select.Trigger id="preferred-model">
                                {selectedModelLabel}
                            </Select.Trigger>
                            <Select.Content align="end">
                                <Select.Item value={SYSTEM_DEFAULT}>System default</Select.Item>
                                {#if data.autoAvailable}
                                    <Select.Item value={AUTO_MODEL_ID}>Auto</Select.Item>
                                {/if}
                                {#each groupedModels as [provider, providerModels] (provider)}
                                    <Select.Group>
                                        <Select.GroupHeading>
                                            {formatProviderName(provider)}
                                        </Select.GroupHeading>
                                        {#each providerModels as model (model.id)}
                                            <Select.Item value={model.id}>
                                                {model.displayName}
                                            </Select.Item>
                                        {/each}
                                    </Select.Group>
                                {/each}
                            </Select.Content>
                        </Select.Root>
                    </SettingRow>
                {/if}

                {#if notifications}
                    <SettingRow
                        label="Notifications"
                        for="run-notifications"
                        description={notificationDescriptions[notifications]}>
                        <Switch.Root
                            id="run-notifications"
                            class="cursor-pointer"
                            checked={notify}
                            disabled={notifications === 'blocked' ||
                                notifications === 'unsupported'}
                            onCheckedChange={saveNotifications} />
                    </SettingRow>
                {/if}

                <SettingRow label="Appearance" description="System follows your device setting.">
                    <ToggleGroup.Root
                        type="single"
                        value={themeStore.preference}
                        onValueChange={(value) => {
                            if (!value) return
                            themeStore.set(value as ThemePreference)
                            toast.success('Saved')
                        }}
                        aria-label="Appearance">
                        {#each themeOptions as option (option.value)}
                            {@const Icon = option.icon}
                            <ToggleGroup.Item value={option.value} class="gap-1.5 px-3">
                                <Icon class="size-4" />
                                {option.label}
                            </ToggleGroup.Item>
                        {/each}
                    </ToggleGroup.Root>
                </SettingRow>
            </SettingRows>
        </Section>
    </div>
</PageContainer>
