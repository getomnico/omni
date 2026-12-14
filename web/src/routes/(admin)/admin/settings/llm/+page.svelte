<script lang="ts">
    import { deserialize, enhance } from '$app/forms'
    import { invalidateAll } from '$app/navigation'
    import { Button } from '$lib/components/ui/button'
    import { Input } from '$lib/components/ui/input'
    import { Label } from '$lib/components/ui/label'
    import * as Alert from '$lib/components/ui/alert'
    import * as Select from '$lib/components/ui/select'
    import * as Command from '$lib/components/ui/command'
    import * as Popover from '$lib/components/ui/popover'
    import * as AlertDialog from '$lib/components/ui/alert-dialog'
    import * as Dialog from '$lib/components/ui/dialog'
    import * as DropdownMenu from '$lib/components/ui/dropdown-menu'
    import * as Tooltip from '$lib/components/ui/tooltip'
    import * as Table from '$lib/components/ui/table'
    import {
        ArrowDown,
        ArrowUp,
        ArrowUpDown,
        Box,
        Check,
        CircleAlert,
        CircleCheck,
        Info,
        ChevronDown,
        ChevronRight,
        ChevronsDownUp,
        ChevronsUpDown,
        CircleDashed,
        Layers,
        Loader2,
        MoreHorizontal,
        Pencil,
        Plus,
        Search,
        SearchX,
        Server,
        Star,
        Trash2,
        TriangleAlert,
        Unplug,
        X,
        Zap,
    } from '@lucide/svelte'
    import { toast } from 'svelte-sonner'
    import { SvelteSet } from 'svelte/reactivity'
    import { MODEL_TIERS, MODEL_TIER_LABELS, type ModelTier } from '$lib/model-selection'
    import type { ActionResult } from '@sveltejs/kit'
    import type { PageData } from './$types'
    import anthropicIcon from '$lib/images/icons/anthropic.svg'
    import openaiIcon from '$lib/images/icons/openai.svg'
    import awsIcon from '$lib/images/icons/aws.svg'
    import geminiIcon from '$lib/images/icons/gemini.svg'
    import azureIcon from '$lib/images/icons/azure.svg'
    import googleIcon from '$lib/images/icons/google.svg'
    import deepseekIcon from '$lib/images/icons/deepseek.svg'

    let { data }: { data: PageData } = $props()

    type ProviderType =
        | 'openai_compatible'
        | 'anthropic'
        | 'bedrock'
        | 'openai'
        | 'gemini'
        | 'azure_foundry'
        | 'vertex_ai'
    type ModelRole = 'default' | 'secondary' | 'unassigned'
    type AssignedRole = Exclude<ModelRole, 'unassigned'>
    type Provider = (typeof data.providers)[number]
    type Model = Provider['models'][number]
    type ConnectionFailure = Awaited<typeof data.connectionErrors>[string]
    type View = 'providers' | 'models'
    type SortKey = 'model' | 'provider' | 'tier' | 'role'

    interface ProviderFormState {
        id?: string
        name: string
        providerType: ProviderType
        apiKey: string
        apiUrl: string
        regionName: string
        projectId: string
        visionMode: string
    }

    interface ModelFormState {
        providerId: string
        modelId: string
        displayName: string
        role: ModelRole
        /** Typed by hand rather than picked from the provider's list. */
        isCustom: boolean
        tier: ModelTier | null
    }

    interface ProviderMeta {
        label: string
        description: string
        icon: string | null
    }

    const providerMeta: Record<ProviderType, ProviderMeta> = {
        anthropic: {
            label: 'Anthropic Claude',
            description: 'Claude models via the Anthropic API',
            icon: anthropicIcon,
        },
        openai: {
            label: 'OpenAI',
            description: 'GPT and o-series models via the OpenAI API',
            icon: openaiIcon,
        },
        bedrock: {
            label: 'AWS Bedrock',
            description: 'Access models through AWS Bedrock with IAM auth',
            icon: awsIcon,
        },
        openai_compatible: {
            label: 'OpenAI Compatible',
            description: 'Use Ollama, vLLM, or another OpenAI-compatible API.',
            icon: null,
        },
        gemini: {
            label: 'Google Gemini',
            description: 'Gemini models via the Google AI API',
            icon: geminiIcon,
        },
        azure_foundry: {
            label: 'Azure AI Foundry',
            description: 'OpenAI and Claude models via Azure AI Foundry',
            icon: azureIcon,
        },
        vertex_ai: {
            label: 'Google Cloud Vertex AI',
            description: 'Claude and Gemini models via Google Cloud Vertex AI',
            icon: googleIcon,
        },
    }

    const providerTypes: ProviderType[] = [
        'openai_compatible',
        'anthropic',
        'openai',
        'gemini',
        'azure_foundry',
        'bedrock',
        'vertex_ai',
    ]
    const multiInstanceTypes: ProviderType[] = ['openai_compatible']
    const visionModeOptions = [
        { value: 'auto', label: 'Auto-detect' },
        { value: 'on', label: 'Always allow image input' },
        { value: 'off', label: 'Never allow image input' },
    ]
    const monochromeIcons: ProviderType[] = ['openai', 'anthropic']
    const TIER_BARS: Record<ModelTier, number> = { fast: 1, balanced: 2, frontier: 3 }
    const TIER_RANK: Record<ModelTier, number> = { fast: 1, balanced: 2, frontier: 3 }
    const sortColumns: { key: SortKey; label: string; hideOnMobile: boolean }[] = [
        { key: 'model', label: 'Model', hideOnMobile: false },
        { key: 'provider', label: 'Provider', hideOnMobile: true },
        { key: 'tier', label: 'Tier', hideOnMobile: false },
        { key: 'role', label: 'Role', hideOnMobile: true },
    ]
    const roleOptions: { value: ModelRole; label: string; hint: string }[] = [
        { value: 'default', label: 'Default', hint: 'Chat and agent responses' },
        { value: 'secondary', label: 'Secondary', hint: 'Quick, lightweight tasks' },
        {
            value: 'unassigned',
            label: 'Unassigned',
            hint: 'Available when choosing a model in chat',
        },
    ]

    const emptyProviderForm: ProviderFormState = {
        name: '',
        providerType: 'anthropic',
        apiKey: '',
        apiUrl: '',
        regionName: '',
        projectId: '',
        visionMode: 'auto',
    }
    const emptyModelForm: ModelFormState = {
        providerId: '',
        modelId: '',
        displayName: '',
        role: 'unassigned',
        isCustom: false,
        tier: null,
    }

    let providerPickerOpen = $state(false)
    let dialogOpen = $state(false)
    let editMode = $state(false)
    let formState = $state<ProviderFormState>({ ...emptyProviderForm })
    let isSubmitting = $state(false)
    let editingHasApiKey = $state(false)
    let testResult = $state<
        { ok: true; message: string } | { ok: false; message: string; detail: string | null } | null
    >(null)

    let modelDialogOpen = $state(false)
    let modelFormState = $state<ModelFormState>({ ...emptyModelForm })
    let isModelSubmitting = $state(false)
    let modelPickerOpen = $state(false)
    let chooseModelProvider = $state(false)
    let editTarget = $state<{ provider: Provider; model: Model } | null>(null)
    let editTier = $state<ModelTier | null>(null)
    let editRole = $state<ModelRole>('unassigned')
    let isEditSaving = $state(false)
    let editRoleHint = $derived.by(() => {
        const hint = roleOptions.find((option) => option.value === editRole)?.hint ?? ''
        if (editRole === 'unassigned') return hint
        const holder = allModels.find(
            ({ model }) =>
                model.id !== editTarget?.model.id &&
                (editRole === 'default' ? model.isDefault : model.isSecondary),
        )
        return holder
            ? `${hint}. Replaces ${holder.model.displayName} as the ${editRole} model.`
            : `${hint}.`
    })
    let modelSearch = $state('')
    let availableModels = $state<{ modelId: string; displayName: string }[]>([])
    let modelsLoading = $state(false)
    /** The custom model the tier list was found not to rate, as `ratingKey`. */
    let unratedModelKey = $state<string | null>(null)
    let ratingKey = $derived(
        modelFormState.isCustom
            ? JSON.stringify([modelFormState.modelId, modelFormState.displayName.trim()])
            : null,
    )
    let needsTier = $derived(ratingKey !== null && unratedModelKey === ratingKey)

    // The display name counts too: on Azure the ID is whatever the deployment was named.
    $effect(() => {
        const key = ratingKey
        if (!modelDialogOpen || key === null) return
        const timer = setTimeout(() => void checkModelRating(key), 300)
        return () => clearTimeout(timer)
    })

    async function checkModelRating(key: string) {
        const [modelId, displayName] = JSON.parse(key) as [string, string]
        const formData = new FormData()
        formData.set('modelId', modelId)
        formData.set('displayName', displayName)
        const response = await fetch('?/checkModelRating', {
            method: 'POST',
            body: formData,
            headers: { 'x-sveltekit-action': 'true' },
        })
        const result = deserialize<{ rated: boolean }, { error: string }>(await response.text())
        if (result.type === 'success' && result.data?.rated === false) unratedModelKey = key
    }

    let modelDeleteForm = $state<HTMLFormElement | null>(null)
    let modelDeleteId = $state<string | null>(null)

    let connectionErrors = $state<Record<string, ConnectionFailure>>({})
    let connectionsChecked = $state(false)
    $effect(() => {
        const pending = data.connectionErrors
        let stale = false
        void pending.then((errors) => {
            if (stale) return
            connectionErrors = errors
            connectionsChecked = true
        })
        return () => {
            stale = true
        }
    })

    let confirmDialogOpen = $state(false)
    let confirmTitle = $state('')
    let confirmDescription = $state('')
    let confirmLabel = $state('Remove')
    let confirmFormRef = $state<HTMLFormElement | null>(null)
    let providerDeleteForms = $state<Record<string, HTMLFormElement>>({})

    let connectedProviders = $derived(
        data.providers.map((provider) => ({
            provider,
            meta: providerMeta[provider.providerType as ProviderType],
        })),
    )
    let allModels = $derived(
        data.providers.flatMap((provider) => provider.models.map((model) => ({ provider, model }))),
    )
    let connectedSingletons = $derived(
        data.providers.filter(
            (provider) => !multiInstanceTypes.includes(provider.providerType as ProviderType),
        ),
    )
    let view = $state<View>('providers')
    let search = $state('')
    let term = $derived(search.trim().toLowerCase())
    let sortKey = $state<SortKey | null>(null)
    let sortAscending = $state(true)
    const expanded = new SvelteSet<string>()
    let expandedInitialised = false
    $effect(() => {
        if (expandedInitialised || data.providers.length === 0) return
        expandedInitialised = true
        expanded.add(data.providers[0].id)
    })
    const searchExpanded = new SvelteSet<string>()

    const views = $derived([
        {
            value: 'providers' as const,
            label: 'Providers',
            Icon: Layers,
            count: data.providers.length,
        },
        { value: 'models' as const, label: 'Models', Icon: Box, count: allModels.length },
    ])

    function matches(...values: string[]): boolean {
        return values.join(' ').toLowerCase().includes(term)
    }
    function providerMatches(provider: Provider): boolean {
        return matches(
            provider.name,
            providerMeta[provider.providerType as ProviderType].label,
            endpointLabel(provider),
        )
    }
    function modelMatches(model: Model): boolean {
        const tier = modelTier(model)
        return matches(
            model.displayName,
            model.modelId,
            tier ? MODEL_TIER_LABELS[tier] : 'not rated',
            ...roleOf(model),
        )
    }
    function shownModels(provider: Provider): Model[] {
        return !term || providerMatches(provider)
            ? provider.models
            : provider.models.filter(modelMatches)
    }
    let visibleProviders = $derived(
        term
            ? data.providers.filter(
                  (provider) => providerMatches(provider) || provider.models.some(modelMatches),
              )
            : data.providers,
    )
    let modelRows = $derived.by(() => {
        const rows = term
            ? allModels.filter(
                  ({ provider, model }) => providerMatches(provider) || modelMatches(model),
              )
            : [...allModels]
        if (sortKey === null) return rows
        const key = sortKey
        const value = ({ provider, model }: (typeof rows)[number]): string | number => {
            switch (key) {
                case 'model':
                    return model.displayName
                case 'provider':
                    return provider.name
                case 'tier': {
                    const tier = modelTier(model)
                    return tier ? TIER_RANK[tier] : 0
                }
                case 'role':
                    return roleOf(model).join(' ')
            }
        }
        const direction = sortAscending ? 1 : -1
        return rows.sort(
            (a, b) =>
                String(value(a)).localeCompare(String(value(b)), undefined, { numeric: true }) *
                direction,
        )
    })
    let allExpanded = $derived(visibleProviders.every((provider) => isExpanded(provider.id)))

    // Searching opens every provider that matches, so the matching models are visible.
    $effect(() => {
        if (!term) return
        searchExpanded.clear()
        for (const provider of visibleProviders) searchExpanded.add(provider.id)
    })

    function isExpanded(id: string): boolean {
        return (term ? searchExpanded : expanded).has(id)
    }
    function toggleProvider(id: string) {
        const ids = term ? searchExpanded : expanded
        if (!ids.delete(id)) ids.add(id)
    }
    function toggleAll() {
        const ids = term ? searchExpanded : expanded
        for (const provider of visibleProviders) {
            if (allExpanded) ids.delete(provider.id)
            else ids.add(provider.id)
        }
    }
    function sortBy(key: SortKey) {
        sortAscending = sortKey === key ? !sortAscending : true
        sortKey = key
    }
    function viewProvider(id: string) {
        search = ''
        view = 'providers'
        expanded.add(id)
    }
    function onTabKeydown(event: KeyboardEvent) {
        if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return
        event.preventDefault()
        view =
            event.key === 'Home'
                ? 'providers'
                : event.key === 'End'
                  ? 'models'
                  : view === 'providers'
                    ? 'models'
                    : 'providers'
        document.getElementById(`${view}-tab`)?.focus()
    }

    function modelTier(model: Model): ModelTier | null {
        return model.routing?.routingTier ?? null
    }
    function roleOf(model: Model): AssignedRole[] {
        return [
            ...(model.isDefault ? (['default'] as const) : []),
            ...(model.isSecondary ? (['secondary'] as const) : []),
        ]
    }
    function modelNoun(count: number): string {
        return count === 1 ? '1 model' : `${count} models`
    }
    function isNamedCompatible(provider: Provider): boolean {
        return (
            provider.providerType === 'openai_compatible' &&
            provider.name !== providerMeta.openai_compatible.label
        )
    }
    function configuredUrl(provider: Provider): URL | null {
        const apiUrl = provider.config.apiUrl
        return typeof apiUrl === 'string' && URL.canParse(apiUrl) ? new URL(apiUrl) : null
    }
    function providerBrand(provider: Provider): { icon: string | null; invertOnDark: boolean } {
        const type = provider.providerType as ProviderType
        const host = configuredUrl(provider)?.hostname
        if (type === 'openai_compatible' && host?.endsWith('deepseek.com'))
            return { icon: deepseekIcon, invertOnDark: false }
        return { icon: providerMeta[type].icon, invertOnDark: monochromeIcons.includes(type) }
    }
    function endpointLabel(provider: Provider): string {
        const url = configuredUrl(provider)
        if (url) return url.host + (url.pathname === '/' ? '' : url.pathname.replace(/\/$/, ''))
        const region = provider.config.regionName
        switch (provider.providerType as ProviderType) {
            case 'anthropic':
                return 'api.anthropic.com'
            case 'openai':
                return 'api.openai.com'
            case 'gemini':
                return 'generativelanguage.googleapis.com'
            case 'bedrock':
                return typeof region === 'string'
                    ? `bedrock-runtime.${region}.amazonaws.com`
                    : providerMeta.bedrock.description
            case 'vertex_ai':
                return typeof region === 'string'
                    ? `${region}-aiplatform.googleapis.com`
                    : providerMeta.vertex_ai.description
            default:
                return providerMeta[provider.providerType as ProviderType].description
        }
    }

    let configuredSingletonTypes = $derived(
        data.providers
            .map((provider) => provider.providerType as ProviderType)
            .filter((type) => !multiInstanceTypes.includes(type)),
    )
    let unconfiguredTypes = $derived(
        providerTypes.filter((type) => !configuredSingletonTypes.includes(type)),
    )
    let filteredModels = $derived.by(() => {
        const tokens = modelSearch.trim().toLowerCase().split(/\s+/).filter(Boolean)
        if (tokens.length === 0) return availableModels
        return availableModels.filter((model) => {
            const haystack = `${model.displayName} ${model.modelId}`.toLowerCase()
            return tokens.every((token) => haystack.includes(token))
        })
    })

    function requestConfirm(
        title: string,
        description: string,
        form: HTMLFormElement,
        label = 'Remove',
    ) {
        confirmTitle = title
        confirmDescription = description
        confirmLabel = label
        confirmFormRef = form
        confirmDialogOpen = true
    }

    function actionMessage(
        resultData: unknown,
        field: 'message' | 'error',
        fallback: string,
    ): string {
        if (resultData && typeof resultData === 'object') {
            const value = (resultData as Record<string, unknown>)[field]
            if (typeof value === 'string') return value
        }
        return fallback
    }

    function connectionFailureReason(failure: ConnectionFailure): string {
        if (failure.statusCode === 401 || failure.statusCode === 403)
            return 'The provider rejected the credentials.'
        if (failure.statusCode === 404) return "The provider's address wasn't found."
        if (failure.statusCode === 429) return 'The provider is rate limiting requests.'
        if (failure.statusCode !== null && failure.statusCode >= 500)
            return 'The provider returned a server error.'
        return 'Check the connection settings.'
    }

    async function postAction(
        action: string,
        fields: Record<string, string>,
        { silent = false }: { silent?: boolean } = {},
    ): Promise<boolean> {
        const formData = new FormData()
        for (const [name, value] of Object.entries(fields)) formData.set(name, value)
        const response = await fetch(`?/${action}`, {
            method: 'POST',
            body: formData,
            headers: { 'x-sveltekit-action': 'true' },
        })
        const result: ActionResult = deserialize(await response.text())
        if (result.type === 'success') {
            await invalidateAll()
            if (!silent) toast.success(actionMessage(result.data, 'message', 'Saved'))
            return true
        }
        if (result.type === 'failure')
            toast.error(actionMessage(result.data, 'error', 'Something went wrong'))
        else toast.error('Something went wrong')
        return false
    }

    function requestModelDelete(model: Model) {
        if (!modelDeleteForm) return
        modelDeleteId = model.id
        requestConfirm(
            'Remove model',
            `Are you sure you want to remove "${model.displayName}"? Existing chats using this model will fall back to the default.`,
            modelDeleteForm,
        )
    }

    function roleLabel(role: ModelRole): string {
        return roleOptions.find((option) => option.value === role)?.label ?? 'Unassigned'
    }

    function openProviderPicker() {
        providerPickerOpen = true
    }

    function openSetupDialog(type: ProviderType) {
        providerPickerOpen = false
        editMode = false
        editingHasApiKey = false
        testResult = null
        formState = { ...emptyProviderForm, providerType: type, name: providerMeta[type].label }
        dialogOpen = true
    }

    function openEditDialog(provider: Provider) {
        providerPickerOpen = false
        editMode = true
        editingHasApiKey = provider.hasApiKey
        testResult = null
        const config = provider.config as Record<string, unknown>
        formState = {
            id: provider.id,
            name: provider.name,
            providerType: provider.providerType as ProviderType,
            apiKey: '',
            apiUrl: typeof config.apiUrl === 'string' ? config.apiUrl : '',
            regionName: typeof config.regionName === 'string' ? config.regionName : '',
            projectId: typeof config.projectId === 'string' ? config.projectId : '',
            visionMode: typeof config.visionMode === 'string' ? config.visionMode : 'auto',
        }
        dialogOpen = true
    }

    function openEditModelDialog(provider: Provider, model: Model) {
        editTarget = { provider, model }
        editTier = modelTier(model)
        editRole = model.isDefault ? 'default' : model.isSecondary ? 'secondary' : 'unassigned'
    }

    async function saveModelEdits(model: Model) {
        isEditSaving = true
        const tierChanged = editTier !== null && editTier !== modelTier(model)
        const currentRole = model.isDefault
            ? 'default'
            : model.isSecondary
              ? 'secondary'
              : 'unassigned'
        const roleChanged = editRole !== currentRole
        let saved = true
        if (tierChanged && editTier)
            saved = await postAction(
                'setModelTier',
                { id: model.id, tier: editTier },
                { silent: roleChanged },
            )
        if (saved && roleChanged)
            saved = await postAction('setModelRole', { id: model.id, role: editRole })
        isEditSaving = false
        if (saved) editTarget = null
    }

    function openAddModelDialog(providerId: string, chooseProvider = false) {
        modelFormState = { ...emptyModelForm, providerId }
        chooseModelProvider = chooseProvider
        unratedModelKey = null
        modelDialogOpen = true
        void loadAvailableModels(providerId)
    }

    async function loadAvailableModels(providerId: string) {
        modelsLoading = true
        availableModels = []
        modelSearch = ''
        try {
            const formData = new FormData()
            formData.set('providerId', providerId)
            const response = await fetch('?/discoverModels', {
                method: 'POST',
                body: formData,
                headers: { 'x-sveltekit-action': 'true' },
            })
            const result = deserialize<
                { models?: { modelId: string; displayName: string }[] },
                { error?: string }
            >(await response.text())
            availableModels = result.type === 'success' ? (result.data?.models ?? []) : []
        } catch {
            availableModels = []
        } finally {
            modelsLoading = false
        }
    }

    function applyModelChoice(model: { modelId: string; displayName: string }) {
        modelFormState.modelId = model.modelId
        modelFormState.isCustom = false
        if (!modelFormState.displayName.trim()) modelFormState.displayName = model.displayName
        modelPickerOpen = false
    }

    function setConnectionError(resultData: unknown, fallback: string) {
        const result = resultData as
            | {
                  error?: string
                  provider?: string | null
                  statusCode?: number | null
                  model?: string | null
              }
            | undefined
        const details = [
            result?.provider,
            result?.model,
            result?.statusCode ? `HTTP ${result.statusCode}` : null,
        ].filter((part): part is string => typeof part === 'string')
        testResult = {
            ok: false,
            message: result?.error ?? fallback,
            detail: details.length > 0 ? details.join(' · ') : null,
        }
    }

    function resetTestResult() {
        testResult = null
    }

    const showApiKey = (type: ProviderType) =>
        type === 'anthropic' ||
        type === 'openai' ||
        type === 'gemini' ||
        type === 'openai_compatible' ||
        type === 'azure_foundry'
    const showApiUrl = (type: ProviderType) =>
        type === 'openai_compatible' || type === 'azure_foundry'
    const apiKeyOptional = (type: ProviderType) =>
        type === 'openai_compatible' || type === 'azure_foundry'
    const showRegion = (type: ProviderType) => type === 'bedrock' || type === 'vertex_ai'
    const showProjectId = (type: ProviderType) => type === 'vertex_ai'
</script>

<div class="bg-background min-h-full p-5 pb-24 sm:p-8 sm:pb-24">
    <div class="mx-auto max-w-5xl space-y-6">
        <header class="flex flex-col gap-5 sm:flex-row sm:items-start sm:justify-between">
            <div>
                <h1 class="text-3xl font-semibold tracking-tight">Model providers</h1>
                <p class="text-muted-foreground mt-2 text-base">
                    Manage the AI providers and models your workspace can use.
                </p>
            </div>
            <Button onclick={openProviderPicker} class="cursor-pointer gap-2 sm:mt-1">
                <Plus class="h-4 w-4" />
                Connect provider
            </Button>
        </header>

        {#if connectedProviders.length > 0}
            <div
                class="flex flex-col gap-3 border-b sm:flex-row sm:items-center sm:justify-between">
                <div role="tablist" aria-label="View by" class="flex gap-6">
                    {#each views as { value, label, Icon, count } (value)}
                        <button
                            type="button"
                            role="tab"
                            id={`${value}-tab`}
                            aria-selected={view === value}
                            aria-controls="providers-panel"
                            tabindex={view === value ? 0 : -1}
                            class={`-mb-px flex cursor-pointer items-center gap-2 border-b-2 pb-3 text-sm font-medium transition-colors ${view === value ? 'border-foreground text-foreground' : 'text-muted-foreground hover:text-foreground border-transparent'}`}
                            onclick={() => (view = value)}
                            onkeydown={onTabKeydown}>
                            <Icon class="h-4 w-4" />
                            {label}
                            <span
                                class="bg-muted text-muted-foreground rounded-md px-1.5 py-0.5 text-xs">
                                {count}
                            </span>
                        </button>
                    {/each}
                </div>
                <div class="flex items-center gap-2 pb-3 sm:pb-2">
                    <div class="relative flex-1 sm:w-72 sm:flex-none">
                        <Search
                            class="text-muted-foreground pointer-events-none absolute top-1/2 left-3 h-4 w-4 -translate-y-1/2" />
                        <Input
                            bind:value={search}
                            type="search"
                            placeholder="Search providers or models"
                            aria-label="Search providers or models"
                            class="pr-9 pl-9 [&::-webkit-search-cancel-button]:hidden" />
                        {#if search}
                            <button
                                type="button"
                                aria-label="Clear search"
                                class="text-muted-foreground hover:text-foreground absolute top-1/2 right-2 flex h-6 w-6 -translate-y-1/2 cursor-pointer items-center justify-center rounded-md"
                                onclick={() => (search = '')}>
                                <X class="h-4 w-4" />
                            </button>
                        {/if}
                    </div>
                    {#if view === 'providers'}
                        {#if visibleProviders.length > 0}
                            <Button
                                variant="outline"
                                size="icon"
                                class="cursor-pointer"
                                aria-label={allExpanded ? 'Collapse all' : 'Expand all'}
                                title={allExpanded ? 'Collapse all' : 'Expand all'}
                                onclick={toggleAll}>
                                {#if allExpanded}
                                    <ChevronsDownUp class="h-4 w-4" />
                                {:else}
                                    <ChevronsUpDown class="h-4 w-4" />
                                {/if}
                            </Button>
                        {/if}
                    {:else}
                        <Button
                            variant="outline"
                            size="icon"
                            class="cursor-pointer"
                            aria-label="Add model"
                            title="Add model"
                            onclick={() => openAddModelDialog(data.providers[0].id, true)}>
                            <Plus class="h-4 w-4" />
                        </Button>
                    {/if}
                </div>
            </div>

            <div id="providers-panel" role="tabpanel" aria-labelledby={`${view}-tab`}>
                {#if view === 'providers' && visibleProviders.length > 0}
                    <div class="space-y-3">
                        {#each visibleProviders as provider (provider.id)}
                            {@const open = isExpanded(provider.id)}
                            {@const models = shownModels(provider)}
                            {@const failure = connectionErrors[provider.id]}
                            {@const defaultModel = provider.models.find((m) => m.isDefault)}
                            <article
                                class="bg-card overflow-hidden rounded-xl border"
                                aria-labelledby={`provider-${provider.id}`}>
                                <div class="relative flex items-center gap-3 px-4 py-4 sm:px-5">
                                    {@render providerLogo(provider, 'lg')}
                                    <div class="min-w-0 flex-1">
                                        <div class="flex items-center gap-2">
                                            <h3
                                                id={`provider-${provider.id}`}
                                                class="min-w-0 truncate text-base font-semibold">
                                                <button
                                                    type="button"
                                                    class="focus-visible:ring-ring/50 cursor-pointer rounded-sm text-left outline-none after:absolute after:inset-0 focus-visible:ring-[3px]"
                                                    aria-expanded={open}
                                                    aria-controls={`models-${provider.id}`}
                                                    onclick={() => toggleProvider(provider.id)}>
                                                    {provider.name}
                                                </button>
                                            </h3>
                                            {#if isNamedCompatible(provider)}
                                                <span
                                                    class="text-muted-foreground hidden shrink-0 rounded-md border px-1.5 py-0.5 text-xs sm:inline">
                                                    OpenAI compatible
                                                </span>
                                            {/if}
                                            {#if defaultModel && !open}
                                                <span
                                                    class="bg-muted text-foreground hidden min-w-0 items-center gap-1 rounded-md border px-1.5 py-0.5 text-xs font-medium sm:inline-flex"
                                                    title={`${defaultModel.displayName} is the default model`}>
                                                    <Star class="h-3 w-3 shrink-0" />
                                                    <span class="truncate">
                                                        {defaultModel.displayName}
                                                    </span>
                                                </span>
                                            {/if}
                                        </div>
                                        <p class="text-muted-foreground truncate text-sm">
                                            {endpointLabel(provider)}
                                            <span class="sm:hidden">
                                                · {modelNoun(provider.models.length)}
                                            </span>
                                        </p>
                                    </div>
                                    <div class="hidden items-center gap-5 sm:flex">
                                        <span
                                            class="text-muted-foreground flex items-center gap-2 text-sm">
                                            <Box class="h-4 w-4" />
                                            {#if models.length !== provider.models.length}
                                                {models.length} of {modelNoun(
                                                    provider.models.length,
                                                )}
                                            {:else}
                                                {modelNoun(models.length)}
                                            {/if}
                                        </span>
                                        {#if failure}
                                            <span
                                                class="bg-destructive/10 text-destructive flex items-center gap-1.5 rounded-full px-2.5 py-1 text-xs font-medium"
                                                title={failure.detail}>
                                                <TriangleAlert class="h-3 w-3" />
                                                Can't connect
                                            </span>
                                        {:else if connectionsChecked}
                                            <span
                                                class="bg-muted text-muted-foreground flex items-center gap-1.5 rounded-full px-2.5 py-1 text-xs font-medium">
                                                <Check class="h-3 w-3" />
                                                Connected
                                            </span>
                                        {/if}
                                    </div>
                                    <div class="flex items-center gap-1">
                                        <span class="bg-border mr-2 hidden h-6 w-px sm:block"
                                        ></span>
                                        <DropdownMenu.Root>
                                            <DropdownMenu.Trigger>
                                                {#snippet child({ props })}
                                                    <Button
                                                        {...props}
                                                        variant="ghost"
                                                        size="icon"
                                                        class="text-muted-foreground hover:text-foreground relative z-10 h-9 w-9 shrink-0 cursor-pointer"
                                                        aria-label={`Actions for ${provider.name}`}>
                                                        <MoreHorizontal class="h-5 w-5" />
                                                    </Button>
                                                {/snippet}
                                            </DropdownMenu.Trigger>
                                            <DropdownMenu.Content align="end" class="w-48">
                                                <DropdownMenu.Item
                                                    class="cursor-pointer"
                                                    onclick={() => openAddModelDialog(provider.id)}>
                                                    <Plus class="mr-2 h-4 w-4" />
                                                    Add model
                                                </DropdownMenu.Item>
                                                <DropdownMenu.Item
                                                    class="cursor-pointer"
                                                    onclick={() => openEditDialog(provider)}>
                                                    <Pencil class="mr-2 h-4 w-4" />
                                                    Edit connection
                                                </DropdownMenu.Item>
                                                <DropdownMenu.Separator />
                                                <DropdownMenu.Item
                                                    class="text-destructive hover:text-destructive focus:text-destructive cursor-pointer"
                                                    onclick={() =>
                                                        requestConfirm(
                                                            `Disconnect ${provider.name}?`,
                                                            `This removes the connection and ${modelNoun(provider.models.length)} from this workspace. Your provider account stays unchanged.`,
                                                            providerDeleteForms[provider.id],
                                                            'Disconnect',
                                                        )}>
                                                    <Unplug class="mr-2 h-4 w-4" />
                                                    Disconnect
                                                </DropdownMenu.Item>
                                            </DropdownMenu.Content>
                                        </DropdownMenu.Root>
                                        <ChevronDown
                                            class={`text-muted-foreground h-4 w-4 shrink-0 transition-transform ${open ? 'rotate-180' : ''}`} />
                                    </div>
                                </div>
                                {#if open}
                                    <div id={`models-${provider.id}`} class="border-t">
                                        {#if failure}
                                            <div
                                                class="bg-destructive/5 flex items-center gap-3 px-4 py-3 sm:px-5">
                                                <TriangleAlert
                                                    class="text-destructive h-4 w-4 shrink-0" />
                                                <p
                                                    class="min-w-0 flex-1 text-sm"
                                                    title={failure.detail}>
                                                    {connectionFailureReason(failure)}
                                                </p>
                                                <Button
                                                    variant="outline"
                                                    size="sm"
                                                    class="shrink-0 cursor-pointer"
                                                    onclick={() => openEditDialog(provider)}>
                                                    Edit connection
                                                </Button>
                                            </div>
                                        {/if}
                                        <ul class="divide-y px-4 sm:pr-5 sm:pl-19">
                                            {#each models as model (model.id)}
                                                <li class="flex items-center gap-2 py-1">
                                                    <button
                                                        type="button"
                                                        class="hover:text-foreground focus-visible:ring-ring/50 flex min-h-11 min-w-0 flex-1 cursor-pointer items-center gap-3 rounded-md text-left text-sm font-medium outline-none focus-visible:ring-[3px]"
                                                        title={model.modelId}
                                                        aria-label={`Edit ${model.displayName}`}
                                                        onclick={() =>
                                                            openEditModelDialog(provider, model)}>
                                                        <Box
                                                            class="text-muted-foreground hidden h-4 w-4 shrink-0 sm:block" />
                                                        <span class="truncate"
                                                            >{model.displayName}</span>
                                                        {@render roleBadges(model)}
                                                    </button>
                                                    {@render tierTag(provider, model)}
                                                    {@render modelMenu(provider, model)}
                                                </li>
                                            {:else}
                                                <li class="text-muted-foreground py-4 text-sm">
                                                    No models added yet.
                                                </li>
                                            {/each}
                                        </ul>
                                        <div class="border-t px-4 py-1 sm:pl-19">
                                            <button
                                                type="button"
                                                class="text-muted-foreground hover:text-foreground flex min-h-11 cursor-pointer items-center gap-2 text-sm font-medium"
                                                aria-label={`Add model to ${provider.name}`}
                                                onclick={() => openAddModelDialog(provider.id)}>
                                                <Plus class="h-4 w-4" />
                                                Add model
                                            </button>
                                        </div>
                                    </div>
                                {/if}
                            </article>
                            <form
                                method="POST"
                                action="?/delete"
                                use:enhance={() =>
                                    async ({ result, update }) => {
                                        await update()
                                        confirmDialogOpen = false
                                        if (result.type === 'success')
                                            toast.success(
                                                actionMessage(
                                                    result.data,
                                                    'message',
                                                    'Provider disconnected',
                                                ),
                                            )
                                        else if (result.type === 'failure')
                                            toast.error(
                                                actionMessage(
                                                    result.data,
                                                    'error',
                                                    'Could not disconnect provider',
                                                ),
                                            )
                                    }}
                                class="hidden"
                                bind:this={providerDeleteForms[provider.id]}>
                                <input type="hidden" name="id" value={provider.id} />
                            </form>
                        {/each}
                    </div>
                {:else if view === 'models' && modelRows.length > 0}
                    <div class="bg-card overflow-hidden rounded-xl border">
                        <Table.Root>
                            <Table.Header class="bg-muted/40">
                                <Table.Row>
                                    {#each sortColumns as { key, label, hideOnMobile } (key)}
                                        <Table.Head
                                            class={`px-4 ${hideOnMobile ? 'hidden sm:table-cell' : ''}`}
                                            aria-sort={sortKey === key
                                                ? sortAscending
                                                    ? 'ascending'
                                                    : 'descending'
                                                : 'none'}>
                                            <button
                                                type="button"
                                                class="text-muted-foreground hover:text-foreground flex cursor-pointer items-center gap-1.5 text-xs font-medium"
                                                onclick={() => sortBy(key)}>
                                                {label}
                                                {#if sortKey === key}
                                                    {#if sortAscending}
                                                        <ArrowUp class="h-3 w-3" />
                                                    {:else}
                                                        <ArrowDown class="h-3 w-3" />
                                                    {/if}
                                                {:else}
                                                    <ArrowUpDown class="h-3 w-3" />
                                                {/if}
                                            </button>
                                        </Table.Head>
                                    {/each}
                                    <Table.Head class="w-12"></Table.Head>
                                </Table.Row>
                            </Table.Header>
                            <Table.Body>
                                {#each modelRows as { provider, model } (model.id)}
                                    <Table.Row>
                                        <Table.Cell class="px-4 py-3">
                                            <button
                                                type="button"
                                                class="flex cursor-pointer items-center gap-3 text-left"
                                                aria-label={`Edit ${model.displayName}`}
                                                onclick={() =>
                                                    openEditModelDialog(provider, model)}>
                                                <Box
                                                    class="text-muted-foreground hidden h-4 w-4 shrink-0 sm:block" />
                                                <span class="min-w-0">
                                                    <span
                                                        class="block truncate text-sm font-medium">
                                                        {model.displayName}
                                                    </span>
                                                    <span
                                                        class="text-muted-foreground block truncate font-mono text-xs">
                                                        {model.modelId}
                                                    </span>
                                                </span>
                                            </button>
                                        </Table.Cell>
                                        <Table.Cell class="hidden px-4 sm:table-cell">
                                            <button
                                                type="button"
                                                class="text-muted-foreground hover:text-foreground flex cursor-pointer items-center gap-2 text-sm"
                                                aria-label={`View ${provider.name} connection`}
                                                onclick={() => viewProvider(provider.id)}>
                                                {@render providerLogo(provider, 'xs')}
                                                {provider.name}
                                            </button>
                                        </Table.Cell>
                                        <Table.Cell class="px-4">
                                            {@render tierTag(provider, model)}
                                        </Table.Cell>
                                        <Table.Cell class="hidden px-4 sm:table-cell">
                                            {#if roleOf(model).length > 0}
                                                {@render roleBadges(model)}
                                            {:else}
                                                <span class="text-muted-foreground">—</span>
                                            {/if}
                                        </Table.Cell>
                                        <Table.Cell class="px-2">
                                            {@render modelMenu(provider, model)}
                                        </Table.Cell>
                                    </Table.Row>
                                {/each}
                            </Table.Body>
                        </Table.Root>
                    </div>
                {:else}
                    <div
                        class="border-muted-foreground/20 bg-card flex flex-col items-center rounded-xl border border-dashed px-6 py-12 text-center">
                        {#if term}
                            <SearchX class="text-muted-foreground h-6 w-6" />
                            <h2 class="mt-3 text-base font-semibold">No matches</h2>
                            <p class="text-muted-foreground mt-1 text-sm">
                                No providers or models match "{search.trim()}".
                            </p>
                            <Button
                                variant="outline"
                                class="mt-4 cursor-pointer"
                                onclick={() => (search = '')}>
                                Clear search
                            </Button>
                        {:else}
                            <Box class="text-muted-foreground h-6 w-6" />
                            <h2 class="mt-3 text-base font-semibold">No models yet</h2>
                            <p class="text-muted-foreground mt-1 text-sm">
                                Add a model from a connected provider.
                            </p>
                            <Button
                                variant="outline"
                                class="mt-4 cursor-pointer"
                                onclick={() => openAddModelDialog(data.providers[0].id, true)}>
                                Add model
                            </Button>
                        {/if}
                    </div>
                {/if}
                <div role="status" class="sr-only">
                    {#if term}
                        {visibleProviders.length} providers and {modelRows.length} models found
                    {/if}
                </div>
            </div>
        {:else}
            <div
                class="border-muted-foreground/20 bg-card rounded-2xl border border-dashed px-6 py-12 text-center">
                <h2 class="text-lg font-semibold">No providers connected</h2>
                <p class="text-muted-foreground mt-2 text-sm">
                    Connect a provider to start using AI features.
                </p>
                <Button onclick={openProviderPicker} class="mt-5 cursor-pointer gap-2">
                    <Plus class="h-4 w-4" /> Connect provider
                </Button>
            </div>
        {/if}
    </div>
</div>

<!-- Provider picker -->
<Dialog.Root bind:open={providerPickerOpen}>
    <Dialog.Content class="sm:max-w-lg">
        <Dialog.Header>
            <Dialog.Title>Connect provider</Dialog.Title>
            <Dialog.Description>Choose a provider or connect your own endpoint.</Dialog.Description>
        </Dialog.Header>
        <div class="space-y-2">
            {#each unconfiguredTypes as type (type)}
                {@const meta = providerMeta[type]}
                <button
                    type="button"
                    class="hover:bg-muted/60 flex w-full cursor-pointer items-center gap-3 rounded-xl border p-3 text-left transition-colors"
                    onclick={() => openSetupDialog(type)}>
                    {@render brandTile(meta.icon, monochromeIcons.includes(type), 'md')}
                    <span class="min-w-0 flex-1">
                        <span class="block text-sm font-semibold">{meta.label}</span>
                        <span class="text-muted-foreground block text-sm">{meta.description}</span>
                    </span>
                    <ChevronRight class="text-muted-foreground h-4 w-4 shrink-0" />
                </button>
            {/each}
        </div>
        {#if connectedSingletons.length > 0}
            <div class="space-y-2">
                <p class="text-muted-foreground text-sm font-medium">Already connected</p>
                {#each connectedSingletons as provider (provider.id)}
                    <button
                        type="button"
                        class="hover:bg-muted/60 flex w-full cursor-pointer items-center gap-3 rounded-xl border p-3 text-left transition-colors"
                        onclick={() => openEditDialog(provider)}>
                        {@render providerLogo(provider, 'md')}
                        <span class="min-w-0 flex-1">
                            <span class="block text-sm font-semibold">
                                {providerMeta[provider.providerType as ProviderType].label}
                            </span>
                            <span class="text-muted-foreground block text-sm">
                                Manage connection
                            </span>
                        </span>
                        <ChevronRight class="text-muted-foreground h-4 w-4 shrink-0" />
                    </button>
                {/each}
            </div>
        {/if}
    </Dialog.Content>
</Dialog.Root>

<!-- Edit model dialog -->
<Dialog.Root
    open={editTarget !== null}
    onOpenChange={(open) => {
        if (!open) editTarget = null
    }}>
    <Dialog.Content class="sm:max-w-md">
        {#if editTarget}
            {@const { provider, model } = editTarget}
            <Dialog.Header>
                <Dialog.Title>Edit model</Dialog.Title>
                <Dialog.Description>{provider.name}</Dialog.Description>
            </Dialog.Header>
            <form
                class="space-y-4"
                onsubmit={(event) => {
                    event.preventDefault()
                    void saveModelEdits(model)
                }}>
                <div class="space-y-2">
                    <Label for="edit-model-id">Model ID</Label>
                    <Input
                        id="edit-model-id"
                        value={model.modelId}
                        readonly
                        class="bg-muted/50 font-mono" />
                </div>
                <div class="space-y-2">
                    <Label for="edit-model-name">Display name</Label>
                    <Input
                        id="edit-model-name"
                        value={model.displayName}
                        readonly
                        class="bg-muted/50" />
                </div>
                <div class="grid gap-4 sm:grid-cols-2">
                    <div class="space-y-2">
                        <Label for="edit-model-tier">Model tier</Label>
                        <Select.Root
                            type="single"
                            value={editTier ?? undefined}
                            onValueChange={(value) => (editTier = value as ModelTier)}>
                            <Select.Trigger id="edit-model-tier" class="w-full cursor-pointer">
                                {editTier ? MODEL_TIER_LABELS[editTier] : 'Not rated'}
                            </Select.Trigger>
                            <Select.Content>
                                {#each MODEL_TIERS as tier (tier)}
                                    <Select.Item value={tier} class="cursor-pointer">
                                        {MODEL_TIER_LABELS[tier]}
                                    </Select.Item>
                                {/each}
                            </Select.Content>
                        </Select.Root>
                    </div>
                    <div class="space-y-2">
                        <Label for="edit-model-role">Workspace role</Label>
                        <Select.Root type="single" bind:value={editRole}>
                            <Select.Trigger id="edit-model-role" class="w-full cursor-pointer">
                                {roleLabel(editRole)}
                            </Select.Trigger>
                            <Select.Content>
                                {#each roleOptions as option (option.value)}
                                    <Select.Item value={option.value} class="cursor-pointer">
                                        {option.label}
                                    </Select.Item>
                                {/each}
                            </Select.Content>
                        </Select.Root>
                    </div>
                </div>
                <p class="text-muted-foreground text-sm">{editRoleHint}</p>
                <Dialog.Footer>
                    <Button
                        variant="outline"
                        type="button"
                        class="cursor-pointer"
                        onclick={() => (editTarget = null)}>
                        Cancel
                    </Button>
                    <Button type="submit" disabled={isEditSaving} class="cursor-pointer">
                        {#if isEditSaving}
                            <Loader2 class="mr-2 h-4 w-4 animate-spin" />Saving...
                        {:else}
                            Save changes
                        {/if}
                    </Button>
                </Dialog.Footer>
            </form>
        {/if}
    </Dialog.Content>
</Dialog.Root>

<!-- Provider connection form. The existing connection fields and validation remain unchanged. -->
<Dialog.Root bind:open={dialogOpen}>
    <Dialog.Content class="max-h-[90vh] overflow-y-auto sm:max-w-lg">
        <Dialog.Header>
            <Dialog.Title
                >{editMode ? 'Edit' : 'Connect'}
                {providerMeta[formState.providerType].label}</Dialog.Title>
            <Dialog.Description>
                {editMode
                    ? 'Update the connection configuration'
                    : providerMeta[formState.providerType].description}
            </Dialog.Description>
        </Dialog.Header>
        <form
            id="llm-provider-form"
            method="POST"
            action={editMode ? '?/edit' : '?/add'}
            use:enhance={() => {
                isSubmitting = true
                testResult = null
                return async ({ result, update }) => {
                    isSubmitting = false
                    if (result.type === 'success') {
                        await update()
                        dialogOpen = false
                        toast.success(
                            actionMessage(
                                result.data,
                                'message',
                                'Operation completed successfully',
                            ),
                        )
                    } else if (result.type === 'failure')
                        setConnectionError(result.data, 'Connection failed')
                    else setConnectionError(null, 'Connection failed')
                }
            }}
            class="space-y-4">
            {#if editMode}<input type="hidden" name="id" value={formState.id} />{/if}
            <input type="hidden" name="providerType" value={formState.providerType} />
            <div class="space-y-2">
                <Label for="provider-name">Display Name *</Label><Input
                    id="provider-name"
                    name="name"
                    bind:value={formState.name}
                    placeholder="e.g., Production Claude"
                    required />
            </div>
            {#if showApiKey(formState.providerType)}
                <div class="space-y-2">
                    <Label for="provider-api-key"
                        >API Key {apiKeyOptional(formState.providerType)
                            ? '(optional)'
                            : editingHasApiKey && editMode
                              ? ''
                              : '*'}</Label>
                    <Input
                        id="provider-api-key"
                        name="apiKey"
                        type="password"
                        bind:value={formState.apiKey}
                        oninput={resetTestResult}
                        placeholder={editingHasApiKey && editMode
                            ? 'Leave empty to keep current key'
                            : formState.providerType === 'anthropic'
                              ? 'sk-ant-...'
                              : 'sk-...'}
                        required={!editMode && !apiKeyOptional(formState.providerType)} />
                </div>
            {/if}
            {#if showApiUrl(formState.providerType)}
                <div class="space-y-2">
                    <Label for="provider-api-url"
                        >{formState.providerType === 'azure_foundry' ? 'Endpoint URL' : 'Base URL'} *</Label>
                    <Input
                        id="provider-api-url"
                        name="apiUrl"
                        bind:value={formState.apiUrl}
                        oninput={resetTestResult}
                        placeholder={formState.providerType === 'azure_foundry'
                            ? 'https://<project>.services.ai.azure.com'
                            : 'https://openrouter.ai/api/v1'}
                        required />
                    {#if formState.providerType === 'openai_compatible'}<p
                            class="text-muted-foreground text-xs">
                            Running the bundled local-inference stack? Use <code
                                class="bg-muted rounded px-1 py-0.5 font-mono text-xs"
                                >http://llama-cpp:8000</code
                            >.
                        </p>{/if}
                </div>
            {/if}
            {#if formState.providerType === 'azure_foundry'}
                <Alert.Root
                    ><Info class="h-4 w-4" /><Alert.Description
                        >Authenticates with the API key above when provided. Otherwise Azure Managed
                        Identity is used, so the VM or container needs a managed identity with the
                        Cognitive Services User role assigned.</Alert.Description
                    ></Alert.Root>
            {/if}
            {#if formState.providerType === 'openai_compatible' || formState.providerType === 'azure_foundry'}
                <div class="space-y-2">
                    <Label>Image input</Label>
                    <input type="hidden" name="visionMode" value={formState.visionMode} />
                    <Select.Root type="single" bind:value={formState.visionMode}>
                        <Select.Trigger class="w-full cursor-pointer"
                            >{visionModeOptions.find(
                                (option) => option.value === formState.visionMode,
                            )?.label ?? 'Auto-detect'}</Select.Trigger>
                        <Select.Content
                            >{#each visionModeOptions as option (option.value)}<Select.Item
                                    value={option.value}
                                    class="cursor-pointer">{option.label}</Select.Item
                                >{/each}</Select.Content>
                    </Select.Root>
                    <p class="text-muted-foreground text-xs">
                        This setting applies to every model on this connection.
                    </p>
                </div>
            {/if}
            {#if showRegion(formState.providerType)}
                <div class="space-y-2">
                    <Label for="provider-region"
                        >{formState.providerType === 'vertex_ai'
                            ? 'GCP Region'
                            : 'AWS Region'}{formState.providerType === 'vertex_ai'
                            ? ' *'
                            : ''}</Label
                    ><Input
                        id="provider-region"
                        name="regionName"
                        bind:value={formState.regionName}
                        oninput={resetTestResult}
                        placeholder={formState.providerType === 'vertex_ai'
                            ? 'us-central1'
                            : 'us-east-1 (auto-detected if empty)'}
                        required={formState.providerType === 'vertex_ai'} />
                </div>
            {/if}
            {#if showProjectId(formState.providerType)}
                <div class="space-y-2">
                    <Label for="provider-project">GCP Project ID *</Label><Input
                        id="provider-project"
                        name="projectId"
                        bind:value={formState.projectId}
                        oninput={resetTestResult}
                        placeholder="my-gcp-project"
                        required />
                </div>
            {/if}
            {#if formState.providerType === 'vertex_ai'}<Alert.Root
                    ><Info class="h-4 w-4" /><Alert.Description
                        >Authentication uses Application Default Credentials (ADC). Ensure the
                        service account has Vertex AI permissions.</Alert.Description
                    ></Alert.Root
                >{/if}
            {#if formState.providerType === 'bedrock'}<Alert.Root
                    ><Info class="h-4 w-4" /><Alert.Description
                        >Ensure your application has appropriate IAM permissions to invoke Bedrock
                        models.</Alert.Description
                    ></Alert.Root
                >{/if}
            {#if testResult}
                {@const connectionResult = testResult}
                {#if connectionResult.ok}<Alert.Root
                        class="border-green-500/50 bg-green-50 text-green-900 dark:bg-green-950/40 dark:text-green-100"
                        ><CircleCheck class="h-4 w-4" /><Alert.Title
                            >{connectionResult.message}</Alert.Title
                        ></Alert.Root>
                {:else}<Alert.Root variant="destructive"
                        ><CircleAlert class="h-4 w-4" /><Tooltip.Provider delayDuration={300}
                            ><Tooltip.Root
                                ><Tooltip.Trigger
                                    >{#snippet child({ props })}<Alert.Title
                                            {...props}
                                            class="cursor-help"
                                            >{connectionResult.message}</Alert.Title
                                        >{/snippet}</Tooltip.Trigger
                                ><Tooltip.Content class="max-w-sm break-words"
                                    >{connectionResult.message}</Tooltip.Content
                                ></Tooltip.Root
                            ></Tooltip.Provider
                        >{#if connectionResult.detail}<Alert.Description
                                >{connectionResult.detail}</Alert.Description
                            >{/if}</Alert.Root
                    >{/if}
            {/if}
        </form>
        <Dialog.Footer>
            <Button
                variant="outline"
                type="button"
                class="cursor-pointer"
                onclick={() => (dialogOpen = false)}>Cancel</Button>
            <Button
                type="submit"
                form="llm-provider-form"
                disabled={isSubmitting}
                class="cursor-pointer"
                >{#if isSubmitting}<Loader2 class="mr-2 h-4 w-4 animate-spin" />{editMode
                        ? 'Updating...'
                        : 'Connecting...'}{:else}{editMode ? 'Update' : 'Connect'}{/if}</Button>
        </Dialog.Footer>
    </Dialog.Content>
</Dialog.Root>

<form
    method="POST"
    action="?/deleteModel"
    class="hidden"
    bind:this={modelDeleteForm}
    use:enhance={() =>
        async ({ result, update }) => {
            await update()
            confirmDialogOpen = false
            if (result.type === 'success')
                toast.success(actionMessage(result.data, 'message', 'Model deleted'))
            else if (result.type === 'failure')
                toast.error(actionMessage(result.data, 'error', 'Could not remove model'))
        }}>
    <input type="hidden" name="id" value={modelDeleteId} />
</form>

{#snippet brandTile(icon: string | null, invertOnDark: boolean, size: 'md' | 'lg')}
    <span
        class={`bg-background text-muted-foreground flex shrink-0 items-center justify-center border dark:bg-white/5 ${size === 'lg' ? 'h-11 w-11 rounded-xl' : 'h-9 w-9 rounded-lg'}`}>
        {#if icon}
            <img
                src={icon}
                alt=""
                class={`object-contain ${invertOnDark ? 'dark:invert' : ''} ${size === 'lg' ? 'h-6 w-6' : 'h-5 w-5'}`} />
        {:else}
            <Server class={size === 'lg' ? 'h-5 w-5' : 'h-4 w-4'} />
        {/if}
    </span>
{/snippet}

{#snippet providerLogo(provider: Provider, size: 'xs' | 'md' | 'lg')}
    {@const brand = providerBrand(provider)}
    {#if size === 'xs'}
        {#if brand.icon}
            <img
                src={brand.icon}
                alt=""
                class={`h-4 w-4 object-contain ${brand.invertOnDark ? 'dark:invert' : ''}`} />
        {:else}
            <Server class="h-4 w-4" />
        {/if}
    {:else}
        {@render brandTile(brand.icon, brand.invertOnDark, size)}
    {/if}
{/snippet}

{#snippet roleBadges(model: Model)}
    <span class="flex shrink-0 items-center gap-1.5">
        {#each roleOf(model) as role (role)}
            <span
                class="bg-muted text-foreground inline-flex shrink-0 items-center gap-1 rounded-md border px-1.5 py-0.5 text-xs font-medium"
                title={role === 'default'
                    ? 'Default for chat and agent responses'
                    : 'For quick, lightweight tasks'}>
                {#if role === 'default'}
                    <Star class="h-3 w-3" />
                    Default
                {:else}
                    <Zap class="h-3 w-3" />
                    Secondary
                {/if}
            </span>
        {/each}
    </span>
{/snippet}

{#snippet tierTag(provider: Provider, model: Model)}
    {@const tier = modelTier(model)}

    {#if tier === null && model.routing !== null}
        <button
            type="button"
            class="text-muted-foreground hover:text-foreground flex w-24 shrink-0 cursor-pointer items-center gap-2 text-sm sm:w-28"
            title="Set a tier so Auto can use this model"
            onclick={() => openEditModelDialog(provider, model)}>
            {@render tierBody(tier)}
        </button>
    {:else}
        <span
            class="text-muted-foreground flex w-24 shrink-0 items-center gap-2 text-sm sm:w-28"
            title={`Model tier · ${tier ? MODEL_TIER_LABELS[tier] : 'Not rated'}`}>
            {@render tierBody(tier)}
        </span>
    {/if}
{/snippet}

{#snippet tierBody(tier: ModelTier | null)}
    {@const filled = tier ? TIER_BARS[tier] : 0}
    <span class="flex items-end gap-0.5" aria-hidden="true">
        {#each [1, 2, 3] as bar (bar)}
            <i
                class={`w-1 rounded-full ${bar === 1 ? 'h-1.5' : bar === 2 ? 'h-2.5' : 'h-3.5'} ${bar <= filled ? 'bg-primary' : 'bg-border'}`}
            ></i>
        {/each}
    </span>
    <span class={tier ? 'text-foreground' : ''}>
        {tier ? MODEL_TIER_LABELS[tier] : 'Not rated'}
    </span>
{/snippet}

{#snippet modelMenu(provider: Provider, model: Model)}
    <DropdownMenu.Root>
        <DropdownMenu.Trigger>
            {#snippet child({ props })}
                <Button
                    {...props}
                    variant="ghost"
                    size="icon"
                    class="text-muted-foreground hover:text-foreground h-9 w-9 shrink-0 cursor-pointer"
                    aria-label={`Actions for ${model.displayName}`}>
                    <MoreHorizontal class="h-5 w-5" />
                </Button>
            {/snippet}
        </DropdownMenu.Trigger>
        <DropdownMenu.Content align="end" class="w-48">
            <DropdownMenu.Item
                class="cursor-pointer"
                onclick={() => openEditModelDialog(provider, model)}>
                <Pencil class="mr-2 h-4 w-4" />
                Edit model
            </DropdownMenu.Item>
            {#if !model.isDefault}
                <DropdownMenu.Item
                    class="cursor-pointer"
                    onclick={() => postAction('setModelRole', { id: model.id, role: 'default' })}>
                    <Star class="mr-2 h-4 w-4" />
                    Set as default
                </DropdownMenu.Item>
            {/if}
            {#if !model.isSecondary}
                <DropdownMenu.Item
                    class="cursor-pointer"
                    onclick={() => postAction('setModelRole', { id: model.id, role: 'secondary' })}>
                    <Zap class="mr-2 h-4 w-4" />
                    Set as secondary
                </DropdownMenu.Item>
            {/if}
            {#if model.isDefault || model.isSecondary}
                <DropdownMenu.Item
                    class="cursor-pointer"
                    onclick={() =>
                        postAction('setModelRole', { id: model.id, role: 'unassigned' })}>
                    <CircleDashed class="mr-2 h-4 w-4" />
                    Clear role
                </DropdownMenu.Item>
            {/if}
            <DropdownMenu.Separator />
            <DropdownMenu.Item
                class="text-destructive hover:text-destructive focus:text-destructive cursor-pointer"
                onclick={() => requestModelDelete(model)}>
                <Trash2 class="mr-2 h-4 w-4" />
                Remove model
            </DropdownMenu.Item>
        </DropdownMenu.Content>
    </DropdownMenu.Root>
{/snippet}

<!-- Add/discover model dialog -->
<Dialog.Root bind:open={modelDialogOpen}>
    <Dialog.Content class="sm:max-w-md">
        <Dialog.Header
            ><Dialog.Title>Add model</Dialog.Title><Dialog.Description
                >Add a model to this provider.</Dialog.Description
            ></Dialog.Header>
        <form
            method="POST"
            action="?/addModel"
            use:enhance={() => {
                isModelSubmitting = true
                return async ({ result, update }) => {
                    await update()
                    isModelSubmitting = false
                    if (result.type === 'success') {
                        modelDialogOpen = false
                        toast.success(
                            actionMessage(result.data, 'message', 'Model added successfully'),
                        )
                    } else if (result.type === 'failure')
                        toast.error(actionMessage(result.data, 'error', 'Something went wrong'))
                }
            }}
            class="space-y-4">
            <input type="hidden" name="providerId" value={modelFormState.providerId} />
            {#if chooseModelProvider}
                <div class="space-y-2">
                    <Label for="model-provider">Provider</Label>
                    <Select.Root
                        type="single"
                        value={modelFormState.providerId}
                        onValueChange={(value) => {
                            modelFormState.providerId = value
                            modelFormState.modelId = ''
                            void loadAvailableModels(value)
                        }}>
                        <Select.Trigger id="model-provider" class="w-full cursor-pointer">
                            {data.providers.find((p) => p.id === modelFormState.providerId)?.name}
                        </Select.Trigger>
                        <Select.Content>
                            {#each data.providers as provider (provider.id)}
                                <Select.Item value={provider.id} class="cursor-pointer">
                                    {provider.name}
                                </Select.Item>
                            {/each}
                        </Select.Content>
                    </Select.Root>
                </div>
            {/if}
            <div class="space-y-2">
                <Label for="model-id-picker">Model ID *</Label>
                <Popover.Root bind:open={modelPickerOpen}>
                    <Popover.Trigger
                        id="model-id-picker"
                        class="dark:bg-input/30 flex w-full cursor-pointer items-center justify-between gap-2 rounded-md border bg-transparent px-3 py-2 text-left text-sm">
                        {#if modelFormState.modelId}<span class="truncate font-mono text-sm"
                                >{modelFormState.modelId}</span
                            >{:else}<span class="text-muted-foreground">Select a model…</span
                            >{/if}<ChevronsUpDown class="h-4 w-4 shrink-0 opacity-50" />
                    </Popover.Trigger>
                    <Popover.Content class="w-[var(--bits-popover-anchor-width)] p-0" align="start">
                        <Command.Root shouldFilter={false}
                            ><Command.Input
                                placeholder="Search or enter a model ID…"
                                bind:value={modelSearch} /><Command.List
                                ><Command.Empty
                                    >{modelsLoading
                                        ? 'Loading model list…'
                                        : 'No models found.'}</Command.Empty
                                ><Command.Group
                                    >{#each filteredModels as option (option.modelId)}<Command.Item
                                            value={`${option.displayName} ${option.modelId}`}
                                            onSelect={() => applyModelChoice(option)}
                                            ><div class="flex flex-col py-0.5">
                                                <span class="text-sm">{option.displayName}</span
                                                ><span
                                                    class="text-muted-foreground font-mono text-xs"
                                                    >{option.modelId}</span>
                                            </div></Command.Item
                                        >{/each}</Command.Group
                                ></Command.List
                            >{#if modelSearch.trim()}<div class="border-t p-1">
                                    <Button
                                        variant="ghost"
                                        size="sm"
                                        type="button"
                                        class="w-full cursor-pointer justify-start"
                                        onclick={() => {
                                            modelFormState.modelId = modelSearch.trim()
                                            modelFormState.isCustom = true
                                            modelPickerOpen = false
                                        }}>Use custom model ID</Button>
                                </div>{/if}</Command.Root>
                    </Popover.Content>
                </Popover.Root>
                <p class="text-muted-foreground text-xs">
                    Search available models or enter any model ID to add it manually.
                </p>
                <input type="hidden" name="modelId" value={modelFormState.modelId} />
            </div>
            <div class="space-y-2">
                <Label for="model-display-name">Display Name *</Label><Input
                    id="model-display-name"
                    name="displayName"
                    bind:value={modelFormState.displayName}
                    placeholder="e.g., Claude Sonnet 4.5"
                    required />
            </div>
            {#if needsTier}
                <div class="space-y-2">
                    <Label for="model-tier">Tier *</Label>
                    <input type="hidden" name="tier" value={modelFormState.tier} />
                    <Select.Root
                        type="single"
                        value={modelFormState.tier ?? undefined}
                        onValueChange={(value) => (modelFormState.tier = value as ModelTier)}>
                        <Select.Trigger id="model-tier" class="w-full cursor-pointer"
                            >{modelFormState.tier
                                ? MODEL_TIER_LABELS[modelFormState.tier]
                                : 'Select a tier…'}</Select.Trigger>
                        <Select.Content>
                            {#each MODEL_TIERS as tier (tier)}
                                <Select.Item value={tier} class="cursor-pointer"
                                    >{MODEL_TIER_LABELS[tier]}</Select.Item>
                            {/each}
                        </Select.Content>
                    </Select.Root>
                    <p class="text-muted-foreground text-xs">
                        Omni doesn't know this model. Auto uses the tier to decide when to pick it.
                    </p>
                </div>
            {/if}
            <div class="space-y-2">
                <Label for="model-role">Role</Label><input
                    type="hidden"
                    name="role"
                    value={modelFormState.role} /><Select.Root
                    type="single"
                    bind:value={modelFormState.role}
                    ><Select.Trigger id="model-role" class="w-full cursor-pointer"
                        >{roleLabel(modelFormState.role)}</Select.Trigger
                    ><Select.Content
                        >{#each roleOptions as option (option.value)}<Select.Item
                                value={option.value}
                                class="cursor-pointer">{option.label}</Select.Item
                            >{/each}</Select.Content
                    ></Select.Root>
            </div>
            <Dialog.Footer
                ><Button
                    variant="outline"
                    type="button"
                    class="cursor-pointer"
                    onclick={() => (modelDialogOpen = false)}>Cancel</Button
                ><Button
                    type="submit"
                    disabled={isModelSubmitting ||
                        !modelFormState.modelId.trim() ||
                        (needsTier && !modelFormState.tier)}
                    class="cursor-pointer"
                    >{#if isModelSubmitting}<Loader2
                            class="mr-2 h-4 w-4 animate-spin" />Adding...{:else}Add model{/if}</Button
                ></Dialog.Footer>
        </form>
    </Dialog.Content>
</Dialog.Root>

<AlertDialog.Root bind:open={confirmDialogOpen}>
    <AlertDialog.Content>
        <AlertDialog.Header
            ><AlertDialog.Title>{confirmTitle}</AlertDialog.Title><AlertDialog.Description
                >{confirmDescription}</AlertDialog.Description
            ></AlertDialog.Header>
        <AlertDialog.Footer
            ><AlertDialog.Cancel class="cursor-pointer">Cancel</AlertDialog.Cancel
            ><AlertDialog.Action
                class="bg-destructive text-destructive-foreground hover:bg-destructive/90 cursor-pointer"
                onclick={() => confirmFormRef?.requestSubmit()}>{confirmLabel}</AlertDialog.Action
            ></AlertDialog.Footer>
    </AlertDialog.Content>
</AlertDialog.Root>
