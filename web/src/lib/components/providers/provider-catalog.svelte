<script lang="ts">
    import { enhance } from '$app/forms'
    import type { SubmitFunction } from '@sveltejs/kit'
    import { Button } from '$lib/components/ui/button'
    import { Input } from '$lib/components/ui/input'
    import { Label } from '$lib/components/ui/label'
    import { Badge } from '$lib/components/ui/badge'
    import * as Card from '$lib/components/ui/card'
    import * as Alert from '$lib/components/ui/alert'
    import * as AlertDialog from '$lib/components/ui/alert-dialog'
    import * as Dialog from '$lib/components/ui/dialog'
    import { Info, Loader2, Pencil, Search, Trash2, TriangleAlert, Zap } from '@lucide/svelte'
    import { toast } from 'svelte-sonner'
    import ProviderIcon from './provider-icon.svelte'
    import type {
        ConfiguredProvider,
        ProviderField,
        ProviderSpec,
    } from '$lib/types/provider-catalog'

    interface ProviderActions {
        add: string
        edit: string
        remove: string
        setCurrent: string
    }

    interface ConfirmText {
        title: string
        description: string
        actionLabel: string
    }

    let {
        specs,
        catalogError,
        providers,
        actions,
        noun,
        setCurrentConfirm = null,
        removeWarning = null,
    }: {
        specs: ProviderSpec[] | null
        catalogError: string | null
        providers: ConfiguredProvider[]
        actions: ProviderActions
        /** Singular, lowercase, e.g. "search provider". */
        noun: string
        setCurrentConfirm?: ((provider: ConfiguredProvider) => ConfirmText) | null
        removeWarning?: ((provider: ConfiguredProvider) => string | null) | null
    } = $props()

    let query = $state('')

    let specByType = $derived(new Map((specs ?? []).map((s) => [s.provider_type, s])))
    let connectedTypes = $derived(new Set(providers.map((p) => p.providerType)))
    let available = $derived((specs ?? []).filter((s) => !connectedTypes.has(s.provider_type)))

    function matches(spec: ProviderSpec, q: string): boolean {
        const needle = q.trim().toLowerCase()
        if (!needle) return true
        return [spec.label, spec.description, spec.provider_type].some((text) =>
            text.toLowerCase().includes(needle),
        )
    }

    let featured = $derived(available.filter((s) => s.featured && matches(s, query)))
    let more = $derived(available.filter((s) => !s.featured && matches(s, query)))
    let hasMore = $derived(available.some((s) => !s.featured))

    // Dialog state
    let dialogOpen = $state(false)
    let dialogSpec = $state<ProviderSpec | null>(null)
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

    function openDialog(spec: ProviderSpec, provider: ConfiguredProvider | null) {
        dialogSpec = spec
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

    function summary(provider: ConfiguredProvider): { label: string; value: string }[] {
        const spec = specByType.get(provider.providerType)
        if (!spec) return []
        return spec.fields
            .filter((f) => f.type !== 'secret')
            .map((f) => ({ label: f.label, value: provider.publicConfig[f.key] }))
            .filter(
                (row): row is { label: string; value: string | number | boolean } =>
                    row.value !== null && row.value !== undefined && row.value !== '',
            )
            .map((row) => ({ label: row.label, value: String(row.value) }))
    }

    // Confirm dialog state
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

    function confirmRemove(event: MouseEvent, provider: ConfiguredProvider) {
        const warning = removeWarning?.(provider)
        askConfirm(
            event,
            {
                title: `Remove ${provider.label}?`,
                description: `This removes the saved configuration for ${provider.label}.${warning ? ` ${warning}` : ''}`,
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

{#snippet communityBadge(spec: ProviderSpec)}
    <Badge
        variant="outline"
        class="text-muted-foreground"
        title={spec.maintainer ? `Maintained by ${spec.maintainer.name}` : undefined}>
        Community
    </Badge>
{/snippet}

{#snippet catalogCard(spec: ProviderSpec, compact: boolean)}
    <button
        type="button"
        class="cursor-pointer text-left disabled:cursor-not-allowed"
        disabled={!specs}
        onclick={() => openDialog(spec, null)}>
        <Card.Root class="hover:border-foreground/20 hover:bg-accent/50 h-full transition-colors">
            <Card.Header class={compact ? 'py-1' : ''}>
                <div class="flex items-start gap-3">
                    <ProviderIcon providerType={spec.provider_type} label={spec.label} />
                    <div class="min-w-0 space-y-1">
                        <div class="flex flex-wrap items-center gap-2">
                            <Card.Title class="text-sm">{spec.label}</Card.Title>
                            {#if spec.tier === 'community'}
                                {@render communityBadge(spec)}
                            {/if}
                        </div>
                        <Card.Description class="text-xs">{spec.description}</Card.Description>
                    </div>
                </div>
            </Card.Header>
        </Card.Root>
    </button>
{/snippet}

<div class="space-y-6">
    {#if catalogError}
        <Alert.Root variant="destructive">
            <TriangleAlert class="h-4 w-4" />
            <Alert.Description>
                We couldn't load the list of providers from the AI service ({catalogError}). Your
                connected providers keep working, but you can't add or edit one until the AI service
                is reachable.
            </Alert.Description>
        </Alert.Root>
    {/if}

    {#if providers.length > 0}
        <div class="grid grid-cols-1 gap-4 lg:grid-cols-2">
            {#each providers as provider (provider.id)}
                {@const spec = specByType.get(provider.providerType) ?? null}
                <Card.Root class="group/card">
                    <Card.Header class="pb-2">
                        <div class="flex items-center gap-3">
                            <ProviderIcon
                                providerType={provider.providerType}
                                label={provider.label} />
                            <div class="min-w-0">
                                <div class="text-base leading-tight font-semibold">
                                    {provider.label}
                                </div>
                                <div class="mt-1 flex flex-wrap items-center gap-1.5">
                                    <Badge
                                        variant="secondary"
                                        class="border-green-200 bg-green-50 text-green-700 dark:border-green-800 dark:bg-green-950 dark:text-green-400">
                                        <span
                                            class="mr-1 inline-block h-1.5 w-1.5 rounded-full bg-green-500"
                                        ></span>
                                        Connected
                                    </Badge>
                                    {#if provider.isCurrent}
                                        <Badge>Current</Badge>
                                    {/if}
                                    {#if spec?.tier === 'community'}
                                        {@render communityBadge(spec)}
                                    {/if}
                                </div>
                            </div>
                        </div>
                        <Card.Action>
                            <div
                                class="flex items-center gap-1 opacity-0 transition-opacity group-hover/card:opacity-100 focus-within:opacity-100">
                                {#if spec}
                                    <Button
                                        variant="ghost"
                                        size="icon"
                                        class="h-8 w-8 cursor-pointer"
                                        title="Edit"
                                        onclick={() => openDialog(spec, provider)}>
                                        <Pencil class="h-4 w-4" />
                                    </Button>
                                {/if}
                                <form method="POST" action={actions.remove} use:enhance={withToast}>
                                    <input type="hidden" name="id" value={provider.id} />
                                    <Button
                                        type="button"
                                        variant="ghost"
                                        size="icon"
                                        class="hover:text-destructive h-8 w-8 cursor-pointer"
                                        title="Remove"
                                        onclick={(e) => confirmRemove(e, provider)}>
                                        <Trash2 class="h-4 w-4" />
                                    </Button>
                                </form>
                            </div>
                        </Card.Action>
                    </Card.Header>
                    <Card.Content class="space-y-3">
                        {#if !spec && specs}
                            <p class="text-muted-foreground text-sm">
                                This provider type ({provider.providerType}) is no longer available
                                in this version of Omni. Remove it and connect another one.
                            </p>
                        {/if}
                        {#each summary(provider) as row (row.label)}
                            <div class="truncate text-sm">
                                <span class="text-muted-foreground">{row.label}:</span>
                                {row.value}
                            </div>
                        {/each}
                        {#if !provider.isCurrent && spec}
                            <form method="POST" action={actions.setCurrent} use:enhance={withToast}>
                                <input type="hidden" name="id" value={provider.id} />
                                <Button
                                    type={setCurrentConfirm ? 'button' : 'submit'}
                                    variant="outline"
                                    size="sm"
                                    class="cursor-pointer gap-1"
                                    onclick={(e) => {
                                        if (setCurrentConfirm) {
                                            askConfirm(e, setCurrentConfirm(provider), false)
                                        }
                                    }}>
                                    <Zap class="h-3 w-3" />
                                    Set as current
                                </Button>
                            </form>
                        {/if}
                    </Card.Content>
                </Card.Root>
            {/each}
        </div>
    {/if}

    {#if available.length > 0}
        <div class="space-y-3">
            <div class="flex flex-wrap items-center justify-between gap-3">
                <h3 class="text-base font-semibold">
                    {providers.length > 0 ? `Add another ${noun}` : `Connect a ${noun}`}
                </h3>
                {#if hasMore}
                    <div class="relative w-full sm:w-64">
                        <Search
                            class="text-muted-foreground pointer-events-none absolute top-1/2 left-2.5 h-4 w-4 -translate-y-1/2" />
                        <Input
                            type="search"
                            bind:value={query}
                            placeholder="Search providers"
                            aria-label="Search providers"
                            class="pl-8" />
                    </div>
                {/if}
            </div>

            {#if featured.length > 0}
                <div class="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
                    {#each featured as spec (spec.provider_type)}
                        {@render catalogCard(spec, false)}
                    {/each}
                </div>
            {/if}

            {#if more.length > 0}
                <div class="space-y-2 pt-2">
                    <h4 class="text-muted-foreground text-sm font-medium">More providers</h4>
                    <div class="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
                        {#each more as spec (spec.provider_type)}
                            {@render catalogCard(spec, true)}
                        {/each}
                    </div>
                </div>
            {/if}

            {#if featured.length === 0 && more.length === 0}
                <p class="text-muted-foreground text-sm">No providers match "{query}".</p>
            {/if}
        </div>
    {/if}
</div>

<Dialog.Root bind:open={dialogOpen}>
    <Dialog.Content class="max-h-[90vh] overflow-y-auto sm:max-w-lg">
        {#if dialogSpec}
            {@const spec = dialogSpec}
            <Dialog.Header>
                <Dialog.Title>{editing ? 'Edit' : 'Connect'} {spec.label}</Dialog.Title>
                <Dialog.Description>{spec.description}</Dialog.Description>
            </Dialog.Header>

            <form
                method="POST"
                action={editing ? actions.edit : actions.add}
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
