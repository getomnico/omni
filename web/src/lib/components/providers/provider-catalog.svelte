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
    import { Button } from '$lib/components/ui/button'
    import { Input } from '$lib/components/ui/input'
    import { Label } from '$lib/components/ui/label'
    import * as Alert from '$lib/components/ui/alert'
    import * as AlertDialog from '$lib/components/ui/alert-dialog'
    import * as Dialog from '$lib/components/ui/dialog'
    import {
        ArrowRight,
        BadgeCheck,
        Info,
        Loader2,
        Pencil,
        Plus,
        Search,
        Trash2,
        TriangleAlert,
    } from '@lucide/svelte'
    import { toast } from 'svelte-sonner'
    import ProviderIcon from './provider-icon.svelte'
    import type { ProviderField } from '$lib/types/provider-catalog'

    let { groups }: { groups: ProviderGroup[] } = $props()

    const COLLAPSED_COUNT = 6

    let query = $state('')
    let activeGroupId = $state<string | null>(null)
    let showAllMore = $state(false)

    let visibleGroups = $derived(
        activeGroupId ? groups.filter((g) => g.id === activeGroupId) : groups,
    )

    interface CatalogEntry {
        group: ProviderGroup
        spec: ProviderSpec
    }

    interface ConnectedEntry {
        group: ProviderGroup
        spec: ProviderSpec | null
        provider: ConfiguredProvider
    }

    function specMatches(entry: CatalogEntry): boolean {
        const needle = query.trim().toLowerCase()
        if (!needle) return true
        return [
            entry.spec.label,
            entry.spec.description,
            entry.spec.provider_type,
            entry.group.label,
        ].some((text) => text.toLowerCase().includes(needle))
    }

    let connected = $derived<ConnectedEntry[]>(
        visibleGroups.flatMap((group) =>
            group.providers.map((provider) => ({
                group,
                provider,
                spec: group.specs?.find((s) => s.provider_type === provider.providerType) ?? null,
            })),
        ),
    )

    let available = $derived<CatalogEntry[]>(
        visibleGroups.flatMap((group) => {
            const taken = new Set(group.providers.map((p) => p.providerType))
            return (group.specs ?? [])
                .filter((spec) => !taken.has(spec.provider_type))
                .map((spec) => ({ group, spec }))
        }),
    )

    let featured = $derived(available.filter((e) => e.spec.featured && specMatches(e)))
    let more = $derived(available.filter((e) => !e.spec.featured && specMatches(e)))
    let searching = $derived(query.trim().length > 0)
    let shownMore = $derived(searching || showAllMore ? more : more.slice(0, COLLAPSED_COUNT))
    let errors = $derived(visibleGroups.filter((g) => g.catalogError))
    let tabs = $derived([
        { id: null, label: 'All' },
        ...groups.map((g) => ({ id: g.id, label: g.label })),
    ])

    function metaLine(group: ProviderGroup, spec: ProviderSpec | null): string {
        const parts = [group.label]
        if (spec?.tier === 'community') {
            parts.push('Community')
            if (spec.maintainer) parts.push(`By ${spec.maintainer.name}`)
        } else if (spec) {
            parts.push('By Omni')
        }
        return parts.join(' · ')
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

    // Confirm dialog
    let confirmOpen = $state(false)
    let confirmText = $state<ConfirmText>({ title: '', description: '', actionLabel: '' })
    let confirmDestructive = $state(true)
    let confirmForm = $state<HTMLFormElement | null>(null)

    function askConfirm(event: MouseEvent, text: ConfirmText, destructive: boolean) {
        confirmForm = (event.currentTarget as HTMLElement).closest('form')
        confirmText = text
        confirmDestructive = destructive
        confirmOpen = true
    }

    function confirmRemove(event: MouseEvent, entry: ConnectedEntry) {
        const warning = entry.group.removeWarning?.(entry.provider)
        askConfirm(
            event,
            {
                title: `Remove ${entry.provider.label}?`,
                description: `This removes the saved configuration for ${entry.provider.label}.${warning ? ` ${warning}` : ''}`,
                actionLabel: 'Remove',
            },
            true,
        )
    }

    const withToast: SubmitFunction = () => {
        return async ({ result, update }) => {
            await update()
            confirmOpen = false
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

{#snippet rowBody(
    name: string,
    providerType: string,
    spec: ProviderSpec | null,
    description: string | null,
    meta: string,
    current: boolean,
)}
    <ProviderIcon {providerType} label={name} />
    <div class="min-w-0 flex-1">
        <div class="flex items-center gap-1.5">
            <span class="truncate text-sm font-semibold">{name}</span>
            {#if spec?.tier === 'core'}
                <span title="Maintained by Omni" class="text-muted-foreground shrink-0">
                    <BadgeCheck class="h-4 w-4" />
                </span>
            {/if}
        </div>
        {#if description}
            <p class="text-muted-foreground truncate text-sm">{description}</p>
        {/if}
        <p class="text-muted-foreground/80 mt-0.5 text-xs">
            {#if current}<span class="text-foreground font-medium">Current</span> ·{/if}
            {meta}
        </p>
    </div>
{/snippet}

{#snippet divider()}
    <span
        class="border-border/70 pointer-events-none absolute right-3 bottom-0 left-[4.25rem] border-b group-hover/row:border-transparent"
    ></span>
{/snippet}

{#snippet catalogList(entries: CatalogEntry[])}
    <ul class="grid grid-cols-1 gap-x-8 md:grid-cols-2">
        {#each entries as entry (`${entry.group.id}:${entry.spec.provider_type}`)}
            <li class="relative">
                <button
                    type="button"
                    class="group/row hover:bg-accent/50 relative -mx-3 flex w-[calc(100%+1.5rem)] cursor-pointer items-center gap-3 rounded-xl px-3 py-3 text-left transition-colors disabled:cursor-not-allowed"
                    disabled={!entry.group.specs}
                    onclick={() => openDialog(entry.group, entry.spec, null)}>
                    {@render rowBody(
                        entry.spec.label,
                        entry.spec.provider_type,
                        entry.spec,
                        entry.spec.description,
                        metaLine(entry.group, entry.spec),
                        false,
                    )}
                    <span
                        class="bg-background flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border opacity-0 transition-opacity group-hover/row:opacity-100 group-focus-visible/row:opacity-100"
                        aria-hidden="true">
                        <Plus class="h-4 w-4" />
                    </span>
                    {@render divider()}
                </button>
            </li>
        {/each}
    </ul>
{/snippet}

<div class="space-y-8">
    <div class="flex flex-col gap-3 sm:flex-row sm:items-center">
        <div class="relative flex-1">
            <Search
                class="text-muted-foreground pointer-events-none absolute top-1/2 left-3 h-4 w-4 -translate-y-1/2" />
            <Input
                type="search"
                bind:value={query}
                placeholder="Search providers"
                aria-label="Search providers"
                class="pl-9" />
        </div>
        {#if groups.length > 1}
            <div class="bg-muted flex shrink-0 rounded-lg p-1" role="tablist">
                {#each tabs as tab (tab.id ?? 'all')}
                    <button
                        type="button"
                        role="tab"
                        aria-selected={activeGroupId === tab.id}
                        class="cursor-pointer rounded-md px-3 py-1 text-sm transition-colors {activeGroupId ===
                        tab.id
                            ? 'bg-background shadow-sm'
                            : 'text-muted-foreground hover:text-foreground'}"
                        onclick={() => (activeGroupId = tab.id)}>
                        {tab.label}
                    </button>
                {/each}
            </div>
        {/if}
    </div>

    {#each errors as group (group.id)}
        <Alert.Root variant="destructive">
            <TriangleAlert class="h-4 w-4" />
            <Alert.Description>
                We couldn't load the list of {group.label.toLowerCase()} providers from the AI service
                ({group.catalogError}). Your connected providers keep working, but you can't add or
                edit one until the AI service is reachable.
            </Alert.Description>
        </Alert.Root>
    {/each}

    {#if connected.length > 0}
        <section class="space-y-1">
            <h3 class="text-base font-semibold">Connected</h3>
            <ul class="grid grid-cols-1 gap-x-8 md:grid-cols-2">
                {#each connected as entry (entry.provider.id)}
                    {@const confirm = entry.group.setCurrentConfirm}
                    <li
                        class="group/row hover:bg-accent/50 relative -mx-3 flex items-center gap-3 rounded-xl px-3 py-3 transition-colors">
                        {@render rowBody(
                            entry.provider.label,
                            entry.provider.providerType,
                            entry.spec,
                            entry.spec
                                ? null
                                : `This provider type (${entry.provider.providerType}) isn't available in this version of Omni.`,
                            metaLine(entry.group, entry.spec),
                            entry.provider.isCurrent,
                        )}
                        <div
                            class="flex shrink-0 items-center gap-1 opacity-0 transition-opacity group-hover/row:opacity-100 focus-within:opacity-100">
                            {#if !entry.provider.isCurrent && entry.spec}
                                <form
                                    method="POST"
                                    action={entry.group.actions.setCurrent}
                                    use:enhance={withToast}>
                                    <input type="hidden" name="id" value={entry.provider.id} />
                                    <Button
                                        type={confirm ? 'button' : 'submit'}
                                        variant="outline"
                                        size="sm"
                                        class="h-8 cursor-pointer"
                                        onclick={(e) => {
                                            if (confirm)
                                                askConfirm(e, confirm(entry.provider), false)
                                        }}>
                                        Set as current
                                    </Button>
                                </form>
                            {/if}
                            {#if entry.spec}
                                {@const spec = entry.spec}
                                <Button
                                    variant="ghost"
                                    size="icon"
                                    class="h-8 w-8 cursor-pointer"
                                    title="Edit"
                                    onclick={() => openDialog(entry.group, spec, entry.provider)}>
                                    <Pencil class="h-4 w-4" />
                                </Button>
                            {/if}
                            <form
                                method="POST"
                                action={entry.group.actions.remove}
                                use:enhance={withToast}>
                                <input type="hidden" name="id" value={entry.provider.id} />
                                <Button
                                    type="button"
                                    variant="ghost"
                                    size="icon"
                                    class="hover:text-destructive h-8 w-8 cursor-pointer"
                                    title="Remove"
                                    onclick={(e) => confirmRemove(e, entry)}>
                                    <Trash2 class="h-4 w-4" />
                                </Button>
                            </form>
                        </div>
                        {@render divider()}
                    </li>
                {/each}
            </ul>
        </section>
    {/if}

    {#if featured.length > 0}
        <section class="space-y-1">
            <h3 class="text-base font-semibold">Featured</h3>
            {@render catalogList(featured)}
        </section>
    {/if}

    {#if more.length > 0}
        <section class="space-y-1">
            <div class="flex items-center justify-between">
                <h3 class="text-base font-semibold">More providers</h3>
                {#if !searching && more.length > COLLAPSED_COUNT}
                    <button
                        type="button"
                        class="text-muted-foreground hover:text-foreground flex cursor-pointer items-center gap-1 text-sm"
                        onclick={() => (showAllMore = !showAllMore)}>
                        {showAllMore ? 'Show fewer' : `Show all ${more.length}`}
                        <ArrowRight class="h-4 w-4" />
                    </button>
                {/if}
            </div>
            {@render catalogList(shownMore)}
        </section>
    {/if}

    {#if searching && featured.length === 0 && more.length === 0}
        <p class="text-muted-foreground text-sm">No providers match "{query}".</p>
    {/if}
</div>

<Dialog.Root bind:open={dialogOpen}>
    <Dialog.Content class="max-h-[90vh] overflow-y-auto sm:max-w-lg">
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

                {#if spec.tier === 'community' && spec.maintainer}
                    <Alert.Root>
                        <Info class="h-4 w-4" />
                        <Alert.Description>
                            {spec.maintainer.name} maintains this provider, not the Omni team. Contact
                            them at {spec.maintainer.contact} if it stops working.
                        </Alert.Description>
                    </Alert.Root>
                {/if}

                {#each spec.fields as field (field.key)}
                    <div class="space-y-2">
                        <Label for="provider-field-{field.key}">
                            {field.label}{isRequired(field) ? ' *' : ''}
                        </Label>
                        <Input
                            id="provider-field-{field.key}"
                            name="config.{field.key}"
                            type={inputType(field)}
                            min={field.type === 'number' ? 1 : undefined}
                            autocomplete={field.type === 'secret' ? 'off' : undefined}
                            bind:value={values[field.key]}
                            placeholder={placeholder(field)}
                            required={isRequired(field)} />
                        {#if field.help}
                            <p class="text-muted-foreground text-sm">{field.help}</p>
                        {/if}
                    </div>
                {/each}

                {#if spec.setup_notice}
                    <Alert.Root>
                        <Info class="h-4 w-4" />
                        <Alert.Description>{spec.setup_notice}</Alert.Description>
                    </Alert.Root>
                {/if}

                {#if spec.docs_url}
                    <a
                        href={spec.docs_url}
                        target="_blank"
                        rel="noopener noreferrer"
                        class="text-sm underline underline-offset-4">
                        Setup guide
                    </a>
                {/if}

                <Dialog.Footer>
                    <Button
                        variant="outline"
                        type="button"
                        class="cursor-pointer"
                        onclick={() => (dialogOpen = false)}>
                        Cancel
                    </Button>
                    <Button type="submit" disabled={isSubmitting} class="cursor-pointer">
                        {#if isSubmitting}
                            <Loader2 class="mr-2 h-4 w-4 animate-spin" />
                            Saving...
                        {:else}
                            {editing ? 'Update' : 'Connect'}
                        {/if}
                    </Button>
                </Dialog.Footer>
            </form>
        {/if}
    </Dialog.Content>
</Dialog.Root>

<AlertDialog.Root bind:open={confirmOpen}>
    <AlertDialog.Content>
        <AlertDialog.Header>
            <AlertDialog.Title>{confirmText.title}</AlertDialog.Title>
            <AlertDialog.Description>{confirmText.description}</AlertDialog.Description>
        </AlertDialog.Header>
        <AlertDialog.Footer>
            <AlertDialog.Cancel class="cursor-pointer">Cancel</AlertDialog.Cancel>
            <AlertDialog.Action
                class="cursor-pointer {confirmDestructive
                    ? 'bg-destructive text-destructive-foreground hover:bg-destructive/90'
                    : ''}"
                onclick={() => confirmForm?.requestSubmit()}>
                {confirmText.actionLabel}
            </AlertDialog.Action>
        </AlertDialog.Footer>
    </AlertDialog.Content>
</AlertDialog.Root>
