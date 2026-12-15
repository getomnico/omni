<script lang="ts">
    import { AUTO_MODEL_ID } from '$lib/model-selection'
    import { browser } from '$app/environment'
    import { enhance } from '$app/forms'
    import { invalidateAll } from '$app/navigation'
    import { ChevronDown, MessageSquare, Monitor, Moon, Search, Sun } from '@lucide/svelte'
    import { tick } from 'svelte'
    import { toast } from 'svelte-sonner'
    import { Button } from '$lib/components/ui/button'
    import * as Command from '$lib/components/ui/command/index.js'
    import * as Dialog from '$lib/components/ui/dialog'
    import { Input } from '$lib/components/ui/input'
    import * as Popover from '$lib/components/ui/popover/index.js'
    import * as Select from '$lib/components/ui/select/index.js'
    import * as ToggleGroup from '$lib/components/ui/toggle-group/index.js'
    import {
        Field,
        InlineAlert,
        PageContainer,
        PageHeader,
        Section,
        SettingRow,
        SettingRows,
    } from '$lib/components/app'
    import { getPreferredModelId, setPreferredModelId, userPreferences } from '$lib/preferences'
    import type { InputMode } from '$lib/components/user-input.svelte'
    import type { ThemePreference } from '$lib/preferences/user-preferences'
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

    let passwordOpen = $state(false)
    let passwordSaving = $state(false)
    let passwordError = $state<string | null>(null)
    let currentPassword = $state('')
    let newPassword = $state('')
    let confirmPassword = $state('')

    $effect(() => {
        if (!passwordOpen) {
            passwordError = null
            currentPassword = ''
            newPassword = ''
            confirmPassword = ''
        }
    })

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
                {#if data.canChangePassword}
                    <SettingRow label="Password">
                        <Button variant="outline" size="sm" onclick={() => (passwordOpen = true)}>
                            Change password
                        </Button>
                    </SettingRow>
                {/if}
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

<Dialog.Root bind:open={passwordOpen}>
    <Dialog.Content size="md">
        <Dialog.Header>
            <Dialog.Title>Change password</Dialog.Title>
            <Dialog.Description>Use at least 8 characters.</Dialog.Description>
        </Dialog.Header>
        <form
            id="change-password-form"
            method="POST"
            action="/change-password"
            class="space-y-4"
            use:enhance={() => {
                passwordSaving = true
                passwordError = null
                return async ({ result }) => {
                    passwordSaving = false
                    if (result.type === 'success') {
                        passwordOpen = false
                        toast.success('Password changed')
                    } else if (result.type === 'failure') {
                        const error = result.data?.error
                        passwordError =
                            typeof error === 'string' ? error : "Couldn't change the password"
                    } else {
                        passwordError = "Couldn't change the password"
                    }
                }
            }}>
            {#if passwordError}
                <InlineAlert tone="danger" title={passwordError} />
            {/if}
            <Field label="Current password" id="currentPassword">
                {#snippet children({ describedBy })}
                    <Input
                        id="currentPassword"
                        name="currentPassword"
                        type="password"
                        autocomplete="current-password"
                        aria-describedby={describedBy}
                        bind:value={currentPassword}
                        required />
                {/snippet}
            </Field>
            <Field label="New password" id="newPassword">
                {#snippet children({ describedBy })}
                    <Input
                        id="newPassword"
                        name="newPassword"
                        type="password"
                        autocomplete="new-password"
                        aria-describedby={describedBy}
                        bind:value={newPassword}
                        required />
                {/snippet}
            </Field>
            <Field label="Confirm new password" id="confirmPassword">
                {#snippet children({ describedBy })}
                    <Input
                        id="confirmPassword"
                        name="confirmPassword"
                        type="password"
                        autocomplete="new-password"
                        aria-describedby={describedBy}
                        bind:value={confirmPassword}
                        required />
                {/snippet}
            </Field>
        </form>
        <Dialog.Footer>
            <Button variant="outline" onclick={() => (passwordOpen = false)}>Cancel</Button>
            <Button type="submit" form="change-password-form" loading={passwordSaving}>
                Change password
            </Button>
        </Dialog.Footer>
    </Dialog.Content>
</Dialog.Root>
