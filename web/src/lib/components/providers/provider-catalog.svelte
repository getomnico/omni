<script lang="ts" module>
    import type { ConfiguredProvider, ProviderSpec } from '$lib/types/provider-catalog'

    export interface ProviderActions {
        add: string
        edit: string
        remove: string
        setCurrent: string
    }

    export interface ConfirmText {
        title: string
        description: string
        actionLabel: string
    }

    /** One kind of provider shown in the catalog, such as web search or web fetch. */
    export interface ProviderGroup {
        id: string
        /** Shown in tabs and in each row's meta line, e.g. "Web search". */
        label: string
        specs: ProviderSpec[] | null
        catalogError: string | null
        providers: ConfiguredProvider[]
        actions: ProviderActions
        setCurrentConfirm?: (provider: ConfiguredProvider) => ConfirmText
        removeWarning?: (provider: ConfiguredProvider) => string | null
    }
</script>

<script lang="ts">
    import { enhance } from '$app/forms'
    import type { SubmitFunction } from '@sveltejs/kit'
    import { tick } from 'svelte'
    import { ChevronDown, MoreHorizontal } from '@lucide/svelte'
    import { toast } from 'svelte-sonner'
    import {
        ConfirmDialog,
        Field,
        InlineAlert,
        List,
        ListRow,
        Section,
        StatusBadge,
    } from '$lib/components/app'
    import { Button } from '$lib/components/ui/button'
    import * as Dialog from '$lib/components/ui/dialog'
    import * as DropdownMenu from '$lib/components/ui/dropdown-menu'
    import { Input } from '$lib/components/ui/input'
    import ProviderIcon from './provider-icon.svelte'
    import type { ProviderField } from '$lib/types/provider-catalog'

    let { groups }: { groups: ProviderGroup[] } = $props()

    const COLLAPSED_COUNT = 6

    let expandedGroups = $state<string[]>([])

    interface CatalogEntry {
        group: ProviderGroup
        spec: ProviderSpec
    }

    interface ConnectedEntry {
        group: ProviderGroup
        spec: ProviderSpec | null
        provider: ConfiguredProvider
    }

    function connectedFor(group: ProviderGroup): ConnectedEntry[] {
        return group.providers.map((provider) => ({
            group,
            provider,
            spec: group.specs?.find((s) => s.provider_type === provider.providerType) ?? null,
        }))
    }

    function availableFor(group: ProviderGroup): CatalogEntry[] {
        // A provider set by the deployment doesn't stop admins adding their own of that type.
        const taken = new Set(group.providers.filter((p) => !p.managed).map((p) => p.providerType))
        const entries = (group.specs ?? [])
            .filter((spec) => !taken.has(spec.provider_type))
            .map((spec) => ({ group, spec }))
        return [
            ...entries.filter((e) => e.spec.featured),
            ...entries.filter((e) => !e.spec.featured),
        ]
    }

    function visibleAvailable(group: ProviderGroup): CatalogEntry[] {
        const entries = availableFor(group)
        return expandedGroups.includes(group.id) ? entries : entries.slice(0, COLLAPSED_COUNT)
    }

    function toggleExpanded(groupId: string) {
        expandedGroups = expandedGroups.includes(groupId)
            ? expandedGroups.filter((id) => id !== groupId)
            : [...expandedGroups, groupId]
    }

    // Setup / edit dialog
    let dialogOpen = $state(false)
    let dialogEntry = $state<CatalogEntry | null>(null)
    let editing = $state<ConfiguredProvider | null>(null)
    let values = $state<Record<string, string>>({})
    let isSubmitting = $state(false)

    function initialValue(field: ProviderField, provider: ConfiguredProvider | null): string {
        if (provider) {
            const stored = provider.publicConfig[field.key]
            return stored === null || stored === undefined ? '' : String(stored)
        }
        return field.type === 'secret' || field.default === null ? '' : String(field.default)
    }

    function openDialog(
        group: ProviderGroup,
        spec: ProviderSpec,
        provider: ConfiguredProvider | null,
    ) {
        dialogEntry = { group, spec }
        editing = provider
        values = Object.fromEntries(spec.fields.map((f) => [f.key, initialValue(f, provider)]))
        dialogOpen = true
    }

    function inputType(field: ProviderField): string {
        if (field.type === 'secret') return 'password'
        if (field.type === 'number') return 'number'
        if (field.type === 'url') return 'url'
        return 'text'
    }

    function hasStoredSecret(field: ProviderField): boolean {
        return !!editing && editing.storedSecrets.includes(field.key)
    }

    function isRequired(field: ProviderField): boolean {
        return field.required && !hasStoredSecret(field)
    }

    function placeholder(field: ProviderField): string {
        if (hasStoredSecret(field)) return 'Leave empty to keep the saved value'
        return field.placeholder ?? ''
    }

    // Row actions share one hidden form: the menu items set its action and id, then submit it.
    let confirmOpen = $state(false)
    let confirmText = $state<ConfirmText>({ title: '', description: '', actionLabel: '' })
    let confirmDestructive = $state(true)
    let pendingAction = $state<{ action: string; id: string }>({ action: '', id: '' })
    let actionForm = $state<HTMLFormElement | null>(null)

    async function runAction(action: string, id: string) {
        pendingAction = { action, id }
        await tick()
        actionForm?.requestSubmit()
    }

    function askConfirm(text: ConfirmText, destructive: boolean, action: string, id: string) {
        confirmText = text
        confirmDestructive = destructive
        pendingAction = { action, id }
        confirmOpen = true
    }

    function confirmRemove(entry: ConnectedEntry) {
        const warning = entry.group.removeWarning?.(entry.provider)
        askConfirm(
            {
                title: `Remove ${entry.provider.label}?`,
                description: `This removes the saved configuration for ${entry.provider.label}.${warning ? ` ${warning}` : ''}`,
                actionLabel: 'Remove provider',
            },
            true,
            entry.group.actions.remove,
            entry.provider.id,
        )
    }

    function setCurrent(entry: ConnectedEntry) {
        const confirmCopy = entry.group.setCurrentConfirm
        if (confirmCopy) {
            askConfirm(
                confirmCopy(entry.provider),
                false,
                entry.group.actions.setCurrent,
                entry.provider.id,
            )
        } else {
            runAction(entry.group.actions.setCurrent, entry.provider.id)
        }
    }

    async function submitConfirmed() {
        await tick()
        actionForm?.requestSubmit()
    }

    const withToast: SubmitFunction = () => {
        return async ({ result, update }) => {
            await update()
            if (result.type === 'success') {
                toast.success(String(result.data?.message ?? 'Saved'))
            } else if (result.type === 'failure') {
                toast.error(String(result.data?.error ?? 'Something went wrong'))
            }
        }
    }

    const submitDialog: SubmitFunction = () => {
        isSubmitting = true
        return async ({ result, update }) => {
            await update({ reset: false })
            isSubmitting = false
            if (result.type === 'success') {
                dialogOpen = false
                toast.success(String(result.data?.message ?? 'Saved'))
            } else if (result.type === 'failure') {
                toast.error(String(result.data?.error ?? 'Something went wrong'))
            }
        }
    }
</script>

<form
    method="POST"
    action={pendingAction.action}
    use:enhance={withToast}
    bind:this={actionForm}
    hidden>
    <input type="hidden" name="id" value={pendingAction.id} />
</form>

{#snippet providerIcon(providerType: string, label: string)}
    <ProviderIcon {providerType} {label} />
{/snippet}

<div class="space-y-10">
    {#each groups as group (group.id)}
        {@const connected = connectedFor(group)}
        {@const available = availableFor(group)}
        <Section
            title={groups.length > 1 ? group.label : 'Providers'}
            description={groups.length > 1 ? undefined : undefined}>
            <div class="space-y-4">
                {#if group.catalogError}
                    <InlineAlert
                        tone="danger"
                        title={`Couldn't load ${group.label.toLowerCase()} providers`}
                        description="Connected providers keep working. You can't add or edit one until the AI service is reachable."
                        details={group.catalogError} />
                {/if}
                <List label={`${group.label} providers`}>
                    {#each connected as entry (entry.provider.id)}
                        <ListRow
                            title={entry.provider.label}
                            meta={entry.provider.managed
                                ? 'Included with your deployment. Add your own provider to use something else.'
                                : entry.spec
                                  ? entry.spec.description
                                  : `The ${entry.provider.providerType} provider isn't available in this version of Omni.`}>
                            {#snippet icon()}
                                {@render providerIcon(
                                    entry.provider.providerType,
                                    entry.provider.label,
                                )}
                            {/snippet}
                            {#snippet status()}
                                {#if entry.provider.isCurrent}
                                    <StatusBadge tone="neutral" label="Current" />
                                {/if}
                                {#if entry.provider.managed}
                                    <StatusBadge tone="neutral" label="Included" />
                                {/if}
                            {/snippet}
                            {#snippet trailing()}
                                {#if !entry.provider.isCurrent && entry.spec}
                                    <Button
                                        variant="outline"
                                        size="sm"
                                        onclick={() => setCurrent(entry)}>Set as current</Button>
                                {/if}
                                {#if !entry.provider.managed}
                                    <DropdownMenu.Root>
                                        <DropdownMenu.Trigger>
                                            {#snippet child({ props })}
                                                <Button
                                                    {...props}
                                                    variant="ghost"
                                                    size="icon-sm"
                                                    aria-label={`Actions for ${entry.provider.label}`}>
                                                    <MoreHorizontal />
                                                </Button>
                                            {/snippet}
                                        </DropdownMenu.Trigger>
                                        <DropdownMenu.Content align="end">
                                            {#if entry.spec}
                                                {@const spec = entry.spec}
                                                <DropdownMenu.Item
                                                    onSelect={() =>
                                                        openDialog(
                                                            entry.group,
                                                            spec,
                                                            entry.provider,
                                                        )}>
                                                    Edit
                                                </DropdownMenu.Item>
                                            {/if}
                                            <DropdownMenu.Item
                                                onSelect={() => confirmRemove(entry)}>
                                                Remove
                                            </DropdownMenu.Item>
                                        </DropdownMenu.Content>
                                    </DropdownMenu.Root>
                                {/if}
                            {/snippet}
                        </ListRow>
                    {/each}
                    {#each visibleAvailable(group) as entry (entry.spec.provider_type)}
                        <ListRow title={entry.spec.label} meta={entry.spec.description}>
                            {#snippet icon()}
                                {@render providerIcon(entry.spec.provider_type, entry.spec.label)}
                            {/snippet}
                            {#snippet trailing()}
                                <Button
                                    variant="outline"
                                    size="sm"
                                    aria-label={`Connect ${entry.spec.label}`}
                                    disabled={!group.specs}
                                    onclick={() => openDialog(group, entry.spec, null)}>
                                    Connect
                                </Button>
                            {/snippet}
                        </ListRow>
                    {/each}
                </List>
                {#if available.length > COLLAPSED_COUNT}
                    <Button variant="ghost" size="sm" onclick={() => toggleExpanded(group.id)}>
                        {expandedGroups.includes(group.id)
                            ? 'Show fewer'
                            : `Show all ${available.length}`}
                        <ChevronDown
                            class={expandedGroups.includes(group.id) ? 'rotate-180' : ''} />
                    </Button>
                {/if}
            </div>
        </Section>
    {/each}
</div>

<Dialog.Root bind:open={dialogOpen}>
    <Dialog.Content class="sm:max-w-md">
        {#if dialogEntry}
            {@const spec = dialogEntry.spec}
            {@const group = dialogEntry.group}
            <Dialog.Header>
                <Dialog.Title>{editing ? 'Edit' : 'Connect'} {spec.label}</Dialog.Title>
                <Dialog.Description>{spec.description}</Dialog.Description>
            </Dialog.Header>

            <form
                method="POST"
                action={editing ? group.actions.edit : group.actions.add}
                use:enhance={submitDialog}
                class="space-y-4">
                {#if editing}
                    <input type="hidden" name="id" value={editing.id} />
                {/if}
                <input type="hidden" name="providerType" value={spec.provider_type} />
                {#each spec.fields as field (field.key)}
                    <Field
                        label={field.label}
                        id={`provider-field-${field.key}`}
                        optional={!isRequired(field)}
                        help={field.help ?? undefined}>
                        {#snippet children({ describedBy })}
                            <Input
                                id={`provider-field-${field.key}`}
                                name={`config.${field.key}`}
                                type={inputType(field)}
                                min={field.type === 'number' ? 1 : undefined}
                                autocomplete={field.type === 'secret' ? 'off' : undefined}
                                bind:value={values[field.key]}
                                placeholder={placeholder(field)}
                                required={isRequired(field)}
                                aria-describedby={describedBy} />
                        {/snippet}
                    </Field>
                {/each}

                {#if spec.setup_notice}
                    <InlineAlert tone="info" title={spec.setup_notice} />
                {/if}

                {#if spec.docs_url}
                    <a
                        href={spec.docs_url}
                        target="_blank"
                        rel="noopener noreferrer"
                        class="text-link text-sm hover:underline">
                        Setup guide
                    </a>
                {/if}

                <Dialog.Footer>
                    <Button variant="outline" type="button" onclick={() => (dialogOpen = false)}>
                        Cancel
                    </Button>
                    <Button type="submit" loading={isSubmitting}>
                        {editing ? 'Save changes' : 'Connect'}
                    </Button>
                </Dialog.Footer>
            </form>
        {/if}
    </Dialog.Content>
</Dialog.Root>

<ConfirmDialog
    bind:open={confirmOpen}
    title={confirmText.title}
    description={confirmText.description}
    confirmLabel={confirmText.actionLabel}
    destructive={confirmDestructive}
    onConfirm={submitConfirmed} />
