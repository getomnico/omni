<script lang="ts">
    import { deserialize, enhance } from '$app/forms'
    import { Button } from '$lib/components/ui/button'
    import { Input } from '$lib/components/ui/input'
    import * as Select from '$lib/components/ui/select'
    import * as Command from '$lib/components/ui/command'
    import * as Popover from '$lib/components/ui/popover'
    import * as Dialog from '$lib/components/ui/dialog'
    import * as DropdownMenu from '$lib/components/ui/dropdown-menu'
    import * as Sheet from '$lib/components/ui/sheet'
    import * as Card from '$lib/components/ui/card'
    import {
        ArrowLeft,
        ChevronDown,
        ChevronRight,
        ChevronsUpDown,
        MoreHorizontal,
        Pencil,
        Plus,
        Server,
        Sparkles,
        Trash2,
        Unplug,
    } from '@lucide/svelte'
    import { toast } from 'svelte-sonner'
    import {
        ConfirmDialog,
        EmptyState,
        Field,
        InlineAlert,
        List,
        ListRow,
        PageContainer,
        PageHeader,
        Section,
        SettingRow,
        SettingRows,
        SettingsTabs,
        SourceLogo,
        StatusBadge,
        type SettingsTab,
    } from '$lib/components/app'
    import { MODEL_TIERS, MODEL_TIER_LABELS, type ModelTier } from '$lib/model-selection'
    import { postFormAction } from '$lib/utils/form-action'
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
    type Provider = (typeof data.providers)[number]
    type Model = Provider['models'][number]
    type ConnectionFailure = Awaited<typeof data.connectionErrors>[string]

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

    /** What the models sheet shows: the list, or a form that replaces it. */
    type SheetView = 'list' | 'add' | 'edit'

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
    const roleOptions: { value: ModelRole; label: string; hint: string }[] = [
        { value: 'default', label: 'Default', hint: 'Chat and agent responses' },
        { value: 'secondary', label: 'Secondary', hint: 'Quick, lightweight tasks' },
        {
            value: 'unassigned',
            label: 'Unassigned',
            hint: 'Available when choosing a model in chat',
        },
    ]
    const NONE = '__none__'

    const tabs: SettingsTab[] = [
        { label: 'Models', href: '/admin/settings/llm' },
        { label: 'Embeddings', href: '/admin/settings/embeddings' },
        { label: 'Web search', href: '/admin/settings/web-search' },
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
    let connectionOpen = $state(false)
    let editMode = $state(false)
    let formState = $state<ProviderFormState>({ ...emptyProviderForm })
    let isSubmitting = $state(false)
    let editingHasApiKey = $state(false)
    let connectionError = $state<{ message: string; detail: string | null } | null>(null)

    let sheetProviderId = $state<string | null>(null)
    let sheetView = $state<SheetView>('list')
    /** Opened straight into the add form, so Cancel closes the sheet instead of showing the list. */
    let addedFromCard = $state(false)
    let modelFormState = $state<ModelFormState>({ ...emptyModelForm })
    let isModelSubmitting = $state(false)
    let modelFormError = $state<string | null>(null)
    let modelPickerOpen = $state(false)
    let editTarget = $state<Model | null>(null)
    let editTier = $state<ModelTier | null>(null)
    let editRole = $state<ModelRole>('unassigned')
    let isEditSaving = $state(false)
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

    let disconnectTarget = $state<Provider | null>(null)
    let disconnectOpen = $state(false)
    let removeModelTarget = $state<Model | null>(null)
    let removeModelOpen = $state(false)

    const sheetProvider = $derived(data.providers.find((p) => p.id === sheetProviderId) ?? null)
    const sheetOpen = $derived(sheetProvider !== null)
    const allModels = $derived(
        data.providers.flatMap((provider) => provider.models.map((model) => ({ provider, model }))),
    )
    const defaultEntry = $derived(allModels.find(({ model }) => model.isDefault))
    const secondaryEntry = $derived(allModels.find(({ model }) => model.isSecondary))
    const connectedSingletons = $derived(
        data.providers.filter(
            (provider) => !multiInstanceTypes.includes(provider.providerType as ProviderType),
        ),
    )
    const configuredSingletonTypes = $derived(
        connectedSingletons.map((provider) => provider.providerType as ProviderType),
    )
    const unconfiguredTypes = $derived(
        providerTypes.filter((type) => !configuredSingletonTypes.includes(type)),
    )
    const filteredModels = $derived.by(() => {
        const tokens = modelSearch.trim().toLowerCase().split(/\s+/).filter(Boolean)
        if (tokens.length === 0) return availableModels
        return availableModels.filter((model) => {
            const haystack = `${model.displayName} ${model.modelId}`.toLowerCase()
            return tokens.every((token) => haystack.includes(token))
        })
    })
    const editRoleHint = $derived.by(() => {
        const hint = roleOptions.find((option) => option.value === editRole)?.hint ?? ''
        if (editRole === 'unassigned') return `${hint}.`
        const holder = allModels.find(
            ({ model }) =>
                model.id !== editTarget?.id &&
                (editRole === 'default' ? model.isDefault : model.isSecondary),
        )
        return holder
            ? `${hint}. Replaces ${holder.model.displayName} as the ${editRole} model.`
            : `${hint}.`
    })

    let connectionErrors = $state<Record<string, ConnectionFailure>>({})
    $effect(() => {
        const pending = data.connectionErrors
        let stale = false
        void pending.then((errors) => {
            if (!stale) connectionErrors = errors
        })
        return () => {
            stale = true
        }
    })
    const failingProviders = $derived(
        data.providers.filter((provider) => connectionErrors[provider.id] !== undefined),
    )

    // The display name counts too: on Azure the ID is whatever the deployment was named.
    $effect(() => {
        const key = ratingKey
        if (sheetView !== 'add' || key === null) return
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

    function modelNoun(count: number): string {
        return count === 1 ? '1 model' : `${count} models`
    }
    function modelTier(model: Model): ModelTier | null {
        return model.routing?.routingTier ?? null
    }
    function roleLabel(role: ModelRole): string {
        return roleOptions.find((option) => option.value === role)?.label ?? 'Unassigned'
    }
    function configuredUrl(provider: Provider): URL | null {
        const apiUrl = provider.config.apiUrl
        return typeof apiUrl === 'string' && URL.canParse(apiUrl) ? new URL(apiUrl) : null
    }
    function providerIcon(provider: Provider): string | null {
        const type = provider.providerType as ProviderType
        if (
            type === 'openai_compatible' &&
            configuredUrl(provider)?.hostname.endsWith('deepseek.com')
        )
            return deepseekIcon
        return providerMeta[type].icon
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
    function connectionFailureReason(failure: ConnectionFailure): string {
        if (failure.statusCode === 401 || failure.statusCode === 403)
            return 'The provider rejected the credentials. Update them to keep using its models.'
        if (failure.statusCode === 404) return "The provider's address wasn't found."
        if (failure.statusCode === 429) return 'The provider is rate limiting requests.'
        if (failure.statusCode !== null && failure.statusCode >= 500)
            return 'The provider returned a server error.'
        return 'Check the connection settings.'
    }

    async function runAction(
        action: string,
        fields: Record<string, string>,
        toastMessage = 'Saved',
    ) {
        const outcome = await postFormAction(action, fields)
        if (!outcome.ok) throw new Error(outcome.error)
        toast.success(outcome.message ?? toastMessage)
    }

    async function assignRole(model: Model, role: ModelRole) {
        try {
            await runAction('setModelRole', { id: model.id, role })
        } catch (error) {
            toast.error(error instanceof Error ? error.message : "That didn't save")
        }
    }

    function openProviderPicker() {
        providerPickerOpen = true
    }

    function openSetup(type: ProviderType) {
        providerPickerOpen = false
        editMode = false
        editingHasApiKey = false
        connectionError = null
        formState = { ...emptyProviderForm, providerType: type, name: providerMeta[type].label }
        connectionOpen = true
    }

    function openEdit(provider: Provider) {
        providerPickerOpen = false
        editMode = true
        editingHasApiKey = provider.hasApiKey
        connectionError = null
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
        connectionOpen = true
    }

    function openModels(provider: Provider) {
        addedFromCard = false
        sheetView = 'list'
        sheetProviderId = provider.id
    }

    function closeSheet() {
        sheetProviderId = null
        sheetView = 'list'
    }

    function openAddModel(provider: Provider, fromCard: boolean) {
        modelFormState = { ...emptyModelForm, providerId: provider.id }
        modelFormError = null
        unratedModelKey = null
        addedFromCard = fromCard
        sheetProviderId = provider.id
        sheetView = 'add'
        void loadAvailableModels(provider.id)
    }

    function openEditModel(model: Model) {
        editTarget = model
        editTier = modelTier(model)
        editRole = model.isDefault ? 'default' : model.isSecondary ? 'secondary' : 'unassigned'
        sheetView = 'edit'
    }

    function backFromForm() {
        if (addedFromCard && sheetView === 'add') closeSheet()
        else sheetView = 'list'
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

    async function saveModelEdits() {
        const model = editTarget
        if (!model) return
        isEditSaving = true
        try {
            const currentRole: ModelRole = model.isDefault
                ? 'default'
                : model.isSecondary
                  ? 'secondary'
                  : 'unassigned'
            if (editTier !== null && editTier !== modelTier(model))
                await runAction('setModelTier', { id: model.id, tier: editTier })
            if (editRole !== currentRole)
                await runAction('setModelRole', { id: model.id, role: editRole })
            sheetView = 'list'
        } catch (error) {
            modelFormError = error instanceof Error ? error.message : "That didn't save"
        } finally {
            isEditSaving = false
        }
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
        connectionError = {
            message: result?.error ?? fallback,
            detail: details.length > 0 ? details.join(' · ') : null,
        }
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

<svelte:head>
    <title>AI providers - Settings - Omni</title>
</svelte:head>

{#snippet logo(icon: string | null, size: 4 | 5 | 6)}
    {#if icon}
        <SourceLogo src={icon} {size} />
    {:else}
        <Server
            class={`text-muted-foreground ${size === 6 ? 'size-6' : size === 5 ? 'size-5' : 'size-4'}`}
            aria-hidden="true" />
    {/if}
{/snippet}

{#snippet modelChoice(entry: { provider: Provider; model: Model } | undefined)}
    {#if entry}
        {@render logo(providerIcon(entry.provider), 4)}
        <span class="truncate">{entry.model.displayName}</span>
        <span class="text-muted-foreground truncate">{entry.provider.name}</span>
    {:else}
        <span class="text-faint-foreground">Choose a model</span>
    {/if}
{/snippet}

<PageContainer>
    <PageHeader title="AI providers" description="The providers and models Omni can use.">
        {#snippet actions()}
            <Button onclick={openProviderPicker}>
                <Plus />
                Connect provider
            </Button>
        {/snippet}
        {#snippet tabs()}
            <SettingsTabs {tabs} label="AI provider sections" />
        {/snippet}
    </PageHeader>

    {#if data.providers.length === 0}
        <EmptyState
            icon={Sparkles}
            title="Connect an AI provider"
            description="Omni needs a model provider to answer questions and write summaries.">
            {#snippet action()}
                <Button variant="outline" onclick={openProviderPicker}>Connect provider</Button>
            {/snippet}
        </EmptyState>
    {:else}
        <div class="space-y-10">
            {#if failingProviders.length > 0}
                <div class="space-y-3">
                    {#each failingProviders as provider (provider.id)}
                        {@const failure = connectionErrors[provider.id]}
                        <InlineAlert
                            tone="danger"
                            title={`Can't connect to ${provider.name}`}
                            description={connectionFailureReason(failure)}
                            details={failure.detail}>
                            {#snippet action()}
                                <Button
                                    variant="outline"
                                    size="sm"
                                    onclick={() => openEdit(provider)}>
                                    Edit connection
                                </Button>
                            {/snippet}
                        </InlineAlert>
                    {/each}
                </div>
            {/if}

            <Section title="Models Omni uses" description="Changes save as you make them.">
                <SettingRows>
                    {#each [{ label: 'Default model', hint: 'Chat and agent responses.', role: 'default' as const, current: defaultEntry }, { label: 'Secondary model', hint: 'Quick, lightweight tasks such as chat titles.', role: 'secondary' as const, current: secondaryEntry }] as row (row.role)}
                        <SettingRow
                            label={row.label}
                            for={`role-${row.role}`}
                            description={row.hint}>
                            <Select.Root
                                type="single"
                                disabled={allModels.length === 0}
                                value={row.current?.model.id ?? NONE}
                                onValueChange={(id) => {
                                    const entry = allModels.find(({ model }) => model.id === id)
                                    if (entry) void assignRole(entry.model, row.role)
                                }}>
                                <Select.Trigger id={`role-${row.role}`} class="max-w-80">
                                    {@render modelChoice(row.current)}
                                </Select.Trigger>
                                <Select.Content align="end">
                                    {#each data.providers.filter((p) => p.models.length > 0) as provider (provider.id)}
                                        <Select.Group>
                                            <Select.GroupHeading
                                                >{provider.name}</Select.GroupHeading>
                                            {#each provider.models as model (model.id)}
                                                <Select.Item value={model.id}>
                                                    {model.displayName}
                                                </Select.Item>
                                            {/each}
                                        </Select.Group>
                                    {/each}
                                </Select.Content>
                            </Select.Root>
                        </SettingRow>
                    {/each}
                </SettingRows>
            </Section>

            <Section title="Providers">
                <div class="grid grid-cols-1 gap-4 md:grid-cols-2">
                    {#each data.providers as provider (provider.id)}
                        {@const failure = connectionErrors[provider.id]}
                        <Card.Root class="gap-0 p-6">
                            <div class="flex items-start gap-3">
                                <span class="flex size-6 shrink-0 items-center justify-center">
                                    {@render logo(providerIcon(provider), 6)}
                                </span>
                                <div class="min-w-0 flex-1">
                                    <div class="flex items-center gap-2">
                                        <span class="truncate text-sm font-medium"
                                            >{provider.name}</span>
                                        {#if failure}
                                            <StatusBadge
                                                tone="danger"
                                                label="Can't connect"
                                                tooltip={failure.detail} />
                                        {/if}
                                    </div>
                                    <p class="text-muted-foreground truncate text-sm">
                                        {endpointLabel(provider)}
                                    </p>
                                </div>
                                <DropdownMenu.Root>
                                    <DropdownMenu.Trigger>
                                        {#snippet child({ props })}
                                            <Button
                                                {...props}
                                                variant="ghost"
                                                size="icon-sm"
                                                aria-label={`Actions for ${provider.name}`}>
                                                <MoreHorizontal />
                                            </Button>
                                        {/snippet}
                                    </DropdownMenu.Trigger>
                                    <DropdownMenu.Content align="end">
                                        <DropdownMenu.Item onclick={() => openEdit(provider)}>
                                            <Pencil />
                                            Edit connection
                                        </DropdownMenu.Item>
                                        <DropdownMenu.Separator />
                                        <DropdownMenu.Item
                                            variant="destructive"
                                            onclick={() => {
                                                disconnectTarget = provider
                                                disconnectOpen = true
                                            }}>
                                            <Unplug />
                                            Disconnect
                                        </DropdownMenu.Item>
                                    </DropdownMenu.Content>
                                </DropdownMenu.Root>
                            </div>
                            <div class="mt-4 flex items-center justify-between">
                                <Button variant="link" onclick={() => openModels(provider)}>
                                    {provider.models.length === 0
                                        ? 'No models yet'
                                        : `View ${modelNoun(provider.models.length)}`}
                                </Button>
                                <Button
                                    variant="outline"
                                    size="sm"
                                    onclick={() => openAddModel(provider, true)}>
                                    <Plus />
                                    Add model
                                </Button>
                            </div>
                        </Card.Root>
                    {/each}
                </div>
            </Section>
        </div>
    {/if}
</PageContainer>

<!-- Provider picker -->
<Dialog.Root bind:open={providerPickerOpen}>
    <Dialog.Content size="md">
        <Dialog.Header>
            <Dialog.Title>Connect provider</Dialog.Title>
            <Dialog.Description>Choose a provider or connect your own endpoint.</Dialog.Description>
        </Dialog.Header>
        <div class="-mx-2">
            {#each unconfiguredTypes as type (type)}
                {@const meta = providerMeta[type]}
                <button
                    type="button"
                    class="hover:bg-accent focus-visible:ring-ring flex w-full cursor-pointer items-center gap-3 rounded-md px-2 py-3 text-left transition-colors duration-150 outline-none focus-visible:ring-2"
                    onclick={() => openSetup(type)}>
                    <span class="flex size-5 shrink-0 items-center justify-center">
                        {@render logo(meta.icon, 5)}
                    </span>
                    <span class="min-w-0 flex-1">
                        <span class="block text-sm font-medium">{meta.label}</span>
                        <span class="text-muted-foreground block text-sm">{meta.description}</span>
                    </span>
                    <ChevronRight
                        class="text-faint-foreground size-4 shrink-0"
                        aria-hidden="true" />
                </button>
            {/each}
        </div>
        {#if connectedSingletons.length > 0}
            <div>
                <p class="text-faint-foreground mb-1 text-xs font-medium">Already connected</p>
                <div class="-mx-2">
                    {#each connectedSingletons as provider (provider.id)}
                        <button
                            type="button"
                            class="hover:bg-accent focus-visible:ring-ring flex w-full cursor-pointer items-center gap-3 rounded-md px-2 py-3 text-left transition-colors duration-150 outline-none focus-visible:ring-2"
                            onclick={() => openEdit(provider)}>
                            <span class="flex size-5 shrink-0 items-center justify-center">
                                {@render logo(providerIcon(provider), 5)}
                            </span>
                            <span class="min-w-0 flex-1">
                                <span class="block text-sm font-medium">{provider.name}</span>
                                <span class="text-muted-foreground block text-sm">
                                    Manage connection
                                </span>
                            </span>
                            <ChevronRight
                                class="text-faint-foreground size-4 shrink-0"
                                aria-hidden="true" />
                        </button>
                    {/each}
                </div>
            </div>
        {/if}
    </Dialog.Content>
</Dialog.Root>

<!-- Provider connection -->
<Sheet.Root bind:open={connectionOpen}>
    <Sheet.Content>
        <form
            id="llm-provider-form"
            method="POST"
            action={editMode ? '?/edit' : '?/add'}
            class="flex min-h-0 flex-1 flex-col"
            use:enhance={() => {
                isSubmitting = true
                connectionError = null
                return async ({ result, update }) => {
                    isSubmitting = false
                    if (result.type === 'success') {
                        await update()
                        connectionOpen = false
                        toast.success(
                            typeof result.data?.message === 'string'
                                ? result.data.message
                                : 'Saved',
                        )
                    } else if (result.type === 'failure')
                        setConnectionError(result.data, 'Connection failed')
                    else setConnectionError(null, 'Connection failed')
                }
            }}>
            {#if editMode}<input type="hidden" name="id" value={formState.id} />{/if}
            <input type="hidden" name="providerType" value={formState.providerType} />
            <Sheet.Header>
                <Sheet.Title class="flex items-center gap-3 text-lg font-semibold">
                    {@render logo(providerMeta[formState.providerType].icon, 5)}
                    {editMode ? 'Edit' : 'Connect'}
                    {providerMeta[formState.providerType].label}
                </Sheet.Title>
            </Sheet.Header>
            <Sheet.Body>
                {#if connectionError}
                    <InlineAlert
                        tone="danger"
                        title="Couldn't connect"
                        description={connectionError.message}
                        details={connectionError.detail ?? undefined} />
                {/if}
                {#if formState.providerType === 'azure_foundry'}
                    <InlineAlert
                        tone="info"
                        title="Authentication"
                        description="Uses the API key when provided. Otherwise Azure Managed Identity is used, so the VM or container needs a managed identity with the Cognitive Services User role." />
                {:else if formState.providerType === 'vertex_ai'}
                    <InlineAlert
                        tone="info"
                        title="Authentication"
                        description="Uses Application Default Credentials. Make sure the service account has Vertex AI permissions." />
                {:else if formState.providerType === 'bedrock'}
                    <InlineAlert
                        tone="info"
                        title="Authentication"
                        description="Make sure your application has IAM permissions to invoke Bedrock models." />
                {/if}
                <div class="space-y-4">
                    <Field label="Display name" id="provider-name">
                        {#snippet children({ describedBy })}
                            <Input
                                id="provider-name"
                                name="name"
                                aria-describedby={describedBy}
                                bind:value={formState.name}
                                placeholder="Production Claude"
                                required />
                        {/snippet}
                    </Field>
                    {#if showApiKey(formState.providerType)}
                        <Field
                            label="API key"
                            id="provider-api-key"
                            optional={apiKeyOptional(formState.providerType)}
                            help={editingHasApiKey && editMode
                                ? 'Leave empty to keep the saved key.'
                                : undefined}>
                            {#snippet children({ describedBy })}
                                <Input
                                    id="provider-api-key"
                                    name="apiKey"
                                    type="password"
                                    autocomplete="off"
                                    aria-describedby={describedBy}
                                    bind:value={formState.apiKey}
                                    oninput={() => (connectionError = null)}
                                    placeholder={editingHasApiKey && editMode
                                        ? '••••••••'
                                        : formState.providerType === 'anthropic'
                                          ? 'sk-ant-...'
                                          : 'sk-...'}
                                    required={!editMode &&
                                        !apiKeyOptional(formState.providerType)} />
                            {/snippet}
                        </Field>
                    {/if}
                    {#if showApiUrl(formState.providerType)}
                        <Field
                            label={formState.providerType === 'azure_foundry'
                                ? 'Endpoint URL'
                                : 'Base URL'}
                            id="provider-api-url"
                            help={formState.providerType === 'openai_compatible'
                                ? 'Running the bundled local-inference stack? Use http://llama-cpp:8000.'
                                : undefined}>
                            {#snippet children({ describedBy })}
                                <Input
                                    id="provider-api-url"
                                    name="apiUrl"
                                    aria-describedby={describedBy}
                                    bind:value={formState.apiUrl}
                                    oninput={() => (connectionError = null)}
                                    placeholder={formState.providerType === 'azure_foundry'
                                        ? 'https://<project>.services.ai.azure.com'
                                        : 'https://openrouter.ai/api/v1'}
                                    required />
                            {/snippet}
                        </Field>
                    {/if}
                    {#if formState.providerType === 'openai_compatible' || formState.providerType === 'azure_foundry'}
                        <Field
                            label="Image input"
                            id="provider-vision"
                            help="Applies to every model on this connection.">
                            {#snippet children()}
                                <input
                                    type="hidden"
                                    name="visionMode"
                                    value={formState.visionMode} />
                                <Select.Root type="single" bind:value={formState.visionMode}>
                                    <Select.Trigger id="provider-vision" class="w-full">
                                        {visionModeOptions.find(
                                            (option) => option.value === formState.visionMode,
                                        )?.label ?? 'Auto-detect'}
                                    </Select.Trigger>
                                    <Select.Content>
                                        {#each visionModeOptions as option (option.value)}
                                            <Select.Item value={option.value}>
                                                {option.label}
                                            </Select.Item>
                                        {/each}
                                    </Select.Content>
                                </Select.Root>
                            {/snippet}
                        </Field>
                    {/if}
                    {#if showRegion(formState.providerType)}
                        <Field
                            label={formState.providerType === 'vertex_ai'
                                ? 'GCP region'
                                : 'AWS region'}
                            id="provider-region"
                            optional={formState.providerType !== 'vertex_ai'}
                            help={formState.providerType === 'bedrock'
                                ? 'Detected automatically when empty.'
                                : undefined}>
                            {#snippet children({ describedBy })}
                                <Input
                                    id="provider-region"
                                    name="regionName"
                                    aria-describedby={describedBy}
                                    bind:value={formState.regionName}
                                    oninput={() => (connectionError = null)}
                                    placeholder={formState.providerType === 'vertex_ai'
                                        ? 'us-central1'
                                        : 'us-east-1'}
                                    required={formState.providerType === 'vertex_ai'} />
                            {/snippet}
                        </Field>
                    {/if}
                    {#if showProjectId(formState.providerType)}
                        <Field label="GCP project ID" id="provider-project">
                            {#snippet children({ describedBy })}
                                <Input
                                    id="provider-project"
                                    name="projectId"
                                    aria-describedby={describedBy}
                                    bind:value={formState.projectId}
                                    oninput={() => (connectionError = null)}
                                    placeholder="my-gcp-project"
                                    required />
                            {/snippet}
                        </Field>
                    {/if}
                </div>
            </Sheet.Body>
            <Sheet.Footer>
                <Button variant="outline" onclick={() => (connectionOpen = false)}>Cancel</Button>
                <Button type="submit" loading={isSubmitting}>
                    {editMode ? 'Save changes' : 'Connect'}
                </Button>
            </Sheet.Footer>
        </form>
    </Sheet.Content>
</Sheet.Root>

<!-- Models of one provider, plus the add and edit forms -->
<Sheet.Root
    open={sheetOpen}
    onOpenChange={(next) => {
        if (!next) closeSheet()
    }}>
    <Sheet.Content>
        {#if sheetProvider}
            {#if sheetView === 'list'}
                <Sheet.Header>
                    <Sheet.Title class="flex items-center gap-3 text-lg font-semibold">
                        {@render logo(providerIcon(sheetProvider), 5)}
                        {sheetProvider.name}
                    </Sheet.Title>
                    <Sheet.Description class="sr-only">
                        Models available from this provider.
                    </Sheet.Description>
                </Sheet.Header>
                <Sheet.Body>
                    <Section title="Models" description={modelNoun(sheetProvider.models.length)}>
                        {#if sheetProvider.models.length === 0}
                            <EmptyState
                                size="inline"
                                title="No models yet"
                                description="Add a model to use it in chat." />
                        {:else}
                            <List label="Models">
                                {#each sheetProvider.models as model (model.id)}
                                    {@const tier = modelTier(model)}
                                    <ListRow
                                        title={model.displayName}
                                        meta={`${model.modelId} · ${tier ? MODEL_TIER_LABELS[tier] : 'Not rated'}`}>
                                        {#snippet status()}
                                            {#if model.isDefault}
                                                <StatusBadge tone="neutral" label="Default" />
                                            {/if}
                                            {#if model.isSecondary}
                                                <StatusBadge tone="neutral" label="Secondary" />
                                            {/if}
                                        {/snippet}
                                        {#snippet trailing()}
                                            <DropdownMenu.Root>
                                                <DropdownMenu.Trigger>
                                                    {#snippet child({ props })}
                                                        <Button
                                                            {...props}
                                                            variant="ghost"
                                                            size="icon-sm"
                                                            aria-label={`Actions for ${model.displayName}`}>
                                                            <MoreHorizontal />
                                                        </Button>
                                                    {/snippet}
                                                </DropdownMenu.Trigger>
                                                <DropdownMenu.Content align="end">
                                                    <DropdownMenu.Item
                                                        onclick={() => openEditModel(model)}>
                                                        <Pencil />
                                                        Edit model
                                                    </DropdownMenu.Item>
                                                    {#if !model.isDefault}
                                                        <DropdownMenu.Item
                                                            onclick={() =>
                                                                assignRole(model, 'default')}>
                                                            Set as default
                                                        </DropdownMenu.Item>
                                                    {/if}
                                                    {#if !model.isSecondary}
                                                        <DropdownMenu.Item
                                                            onclick={() =>
                                                                assignRole(model, 'secondary')}>
                                                            Set as secondary
                                                        </DropdownMenu.Item>
                                                    {/if}
                                                    {#if model.isDefault || model.isSecondary}
                                                        <DropdownMenu.Item
                                                            onclick={() =>
                                                                assignRole(model, 'unassigned')}>
                                                            Clear role
                                                        </DropdownMenu.Item>
                                                    {/if}
                                                    <DropdownMenu.Separator />
                                                    <DropdownMenu.Item
                                                        variant="destructive"
                                                        onclick={() => {
                                                            removeModelTarget = model
                                                            removeModelOpen = true
                                                        }}>
                                                        <Trash2 />
                                                        Remove model
                                                    </DropdownMenu.Item>
                                                </DropdownMenu.Content>
                                            </DropdownMenu.Root>
                                        {/snippet}
                                    </ListRow>
                                {/each}
                            </List>
                        {/if}
                    </Section>
                </Sheet.Body>
                <Sheet.Footer>
                    <Button variant="outline" onclick={closeSheet}>Close</Button>
                    <Button onclick={() => openAddModel(sheetProvider, false)}>
                        <Plus />
                        Add model
                    </Button>
                </Sheet.Footer>
            {:else if sheetView === 'add'}
                <form
                    method="POST"
                    action="?/addModel"
                    class="flex min-h-0 flex-1 flex-col"
                    use:enhance={() => {
                        isModelSubmitting = true
                        modelFormError = null
                        return async ({ result, update }) => {
                            await update()
                            isModelSubmitting = false
                            if (result.type === 'success') {
                                toast.success(
                                    typeof result.data?.message === 'string'
                                        ? result.data.message
                                        : 'Model added',
                                )
                                if (addedFromCard) closeSheet()
                                else sheetView = 'list'
                            } else if (result.type === 'failure') {
                                modelFormError =
                                    typeof result.data?.error === 'string'
                                        ? result.data.error
                                        : "Couldn't add the model"
                            }
                        }
                    }}>
                    <input type="hidden" name="providerId" value={modelFormState.providerId} />
                    <input type="hidden" name="modelId" value={modelFormState.modelId} />
                    <Sheet.Header>
                        <Sheet.Title class="flex items-center gap-3 text-lg font-semibold">
                            {@render logo(providerIcon(sheetProvider), 5)}
                            Add model to {sheetProvider.name}
                        </Sheet.Title>
                    </Sheet.Header>
                    <Sheet.Body>
                        {#if modelFormError}
                            <InlineAlert
                                tone="danger"
                                title="Couldn't add the model"
                                description={modelFormError} />
                        {/if}
                        <div class="space-y-4">
                            <Field
                                label="Model ID"
                                id="model-id-picker"
                                help="Search the provider's models, or type any model ID to add it by hand.">
                                {#snippet children({ describedBy })}
                                    <Popover.Root bind:open={modelPickerOpen}>
                                        <Popover.Trigger
                                            id="model-id-picker"
                                            aria-describedby={describedBy}>
                                            {#snippet child({ props })}
                                                <Button
                                                    {...props}
                                                    variant="outline"
                                                    class="w-full justify-between font-normal">
                                                    {#if modelFormState.modelId}
                                                        <span class="truncate font-mono">
                                                            {modelFormState.modelId}
                                                        </span>
                                                    {:else}
                                                        <span class="text-faint-foreground"
                                                            >Choose a model</span>
                                                    {/if}
                                                    <ChevronsUpDown class="text-muted-foreground" />
                                                </Button>
                                            {/snippet}
                                        </Popover.Trigger>
                                        <Popover.Content
                                            class="w-(--bits-popover-anchor-width) p-0"
                                            align="start">
                                            <Command.Root shouldFilter={false}>
                                                <Command.Input
                                                    placeholder="Search or enter a model ID"
                                                    bind:value={modelSearch} />
                                                <Command.List>
                                                    <Command.Empty>
                                                        {modelsLoading
                                                            ? 'Loading models'
                                                            : 'No models found.'}
                                                    </Command.Empty>
                                                    <Command.Group>
                                                        {#each filteredModels as option (option.modelId)}
                                                            <Command.Item
                                                                value={`${option.displayName} ${option.modelId}`}
                                                                onSelect={() =>
                                                                    applyModelChoice(option)}>
                                                                <div class="flex flex-col py-0.5">
                                                                    <span class="text-sm">
                                                                        {option.displayName}
                                                                    </span>
                                                                    <span
                                                                        class="text-muted-foreground font-mono text-xs">
                                                                        {option.modelId}
                                                                    </span>
                                                                </div>
                                                            </Command.Item>
                                                        {/each}
                                                    </Command.Group>
                                                </Command.List>
                                                {#if modelSearch.trim()}
                                                    <div class="border-border border-t p-1">
                                                        <Button
                                                            variant="ghost"
                                                            size="sm"
                                                            class="w-full justify-start"
                                                            onclick={() => {
                                                                modelFormState.modelId =
                                                                    modelSearch.trim()
                                                                modelFormState.isCustom = true
                                                                modelPickerOpen = false
                                                            }}>
                                                            Use custom model ID
                                                        </Button>
                                                    </div>
                                                {/if}
                                            </Command.Root>
                                        </Popover.Content>
                                    </Popover.Root>
                                {/snippet}
                            </Field>
                            <Field label="Display name" id="model-display-name">
                                {#snippet children({ describedBy })}
                                    <Input
                                        id="model-display-name"
                                        name="displayName"
                                        aria-describedby={describedBy}
                                        bind:value={modelFormState.displayName}
                                        placeholder="Claude Sonnet 4.5"
                                        required />
                                {/snippet}
                            </Field>
                            {#if needsTier}
                                <Field
                                    label="Tier"
                                    id="model-tier"
                                    help="Omni doesn't know this model. Auto uses the tier to decide when to pick it.">
                                    {#snippet children()}
                                        <input
                                            type="hidden"
                                            name="tier"
                                            value={modelFormState.tier} />
                                        <Select.Root
                                            type="single"
                                            value={modelFormState.tier ?? undefined}
                                            onValueChange={(value) =>
                                                (modelFormState.tier = value as ModelTier)}>
                                            <Select.Trigger id="model-tier" class="w-full">
                                                {modelFormState.tier
                                                    ? MODEL_TIER_LABELS[modelFormState.tier]
                                                    : 'Choose a tier'}
                                            </Select.Trigger>
                                            <Select.Content>
                                                {#each MODEL_TIERS as tier (tier)}
                                                    <Select.Item value={tier}>
                                                        {MODEL_TIER_LABELS[tier]}
                                                    </Select.Item>
                                                {/each}
                                            </Select.Content>
                                        </Select.Root>
                                    {/snippet}
                                </Field>
                            {/if}
                            <Field
                                label="Role"
                                id="model-role"
                                help={roleOptions.find((o) => o.value === modelFormState.role)
                                    ?.hint}>
                                {#snippet children()}
                                    <input type="hidden" name="role" value={modelFormState.role} />
                                    <Select.Root type="single" bind:value={modelFormState.role}>
                                        <Select.Trigger id="model-role" class="w-full">
                                            {roleLabel(modelFormState.role)}
                                        </Select.Trigger>
                                        <Select.Content>
                                            {#each roleOptions as option (option.value)}
                                                <Select.Item value={option.value}>
                                                    {option.label}
                                                </Select.Item>
                                            {/each}
                                        </Select.Content>
                                    </Select.Root>
                                {/snippet}
                            </Field>
                        </div>
                    </Sheet.Body>
                    <Sheet.Footer>
                        <Button variant="outline" onclick={backFromForm}>
                            {addedFromCard ? 'Cancel' : 'Back'}
                        </Button>
                        <Button
                            type="submit"
                            loading={isModelSubmitting}
                            disabled={!modelFormState.modelId.trim() ||
                                (needsTier && !modelFormState.tier)}>
                            Add model
                        </Button>
                    </Sheet.Footer>
                </form>
            {:else if editTarget}
                <form
                    class="flex min-h-0 flex-1 flex-col"
                    onsubmit={(event) => {
                        event.preventDefault()
                        modelFormError = null
                        void saveModelEdits()
                    }}>
                    <Sheet.Header>
                        <Sheet.Title class="flex items-center gap-3 text-lg font-semibold">
                            <Button
                                type="button"
                                variant="ghost"
                                size="icon-sm"
                                aria-label="Back to models"
                                onclick={() => (sheetView = 'list')}>
                                <ArrowLeft />
                            </Button>
                            Edit {editTarget.displayName}
                        </Sheet.Title>
                    </Sheet.Header>
                    <Sheet.Body>
                        {#if modelFormError}
                            <InlineAlert
                                tone="danger"
                                title="Couldn't save"
                                description={modelFormError} />
                        {/if}
                        <div class="space-y-4">
                            <Field label="Model ID" id="edit-model-id">
                                {#snippet children()}
                                    <Input
                                        id="edit-model-id"
                                        value={editTarget?.modelId}
                                        readonly
                                        class="bg-muted font-mono" />
                                {/snippet}
                            </Field>
                            <Field label="Display name" id="edit-model-name">
                                {#snippet children()}
                                    <Input
                                        id="edit-model-name"
                                        value={editTarget?.displayName}
                                        readonly
                                        class="bg-muted" />
                                {/snippet}
                            </Field>
                            <Field label="Model tier" id="edit-model-tier">
                                {#snippet children()}
                                    <Select.Root
                                        type="single"
                                        value={editTier ?? undefined}
                                        onValueChange={(value) => (editTier = value as ModelTier)}>
                                        <Select.Trigger id="edit-model-tier" class="w-full">
                                            {editTier ? MODEL_TIER_LABELS[editTier] : 'Not rated'}
                                        </Select.Trigger>
                                        <Select.Content>
                                            {#each MODEL_TIERS as tier (tier)}
                                                <Select.Item value={tier}>
                                                    {MODEL_TIER_LABELS[tier]}
                                                </Select.Item>
                                            {/each}
                                        </Select.Content>
                                    </Select.Root>
                                {/snippet}
                            </Field>
                            <Field label="Workspace role" id="edit-model-role" help={editRoleHint}>
                                {#snippet children()}
                                    <Select.Root type="single" bind:value={editRole}>
                                        <Select.Trigger id="edit-model-role" class="w-full">
                                            {roleLabel(editRole)}
                                        </Select.Trigger>
                                        <Select.Content>
                                            {#each roleOptions as option (option.value)}
                                                <Select.Item value={option.value}>
                                                    {option.label}
                                                </Select.Item>
                                            {/each}
                                        </Select.Content>
                                    </Select.Root>
                                {/snippet}
                            </Field>
                        </div>
                    </Sheet.Body>
                    <Sheet.Footer>
                        <Button
                            type="button"
                            variant="outline"
                            onclick={() => (sheetView = 'list')}>
                            Cancel
                        </Button>
                        <Button type="submit" loading={isEditSaving}>Save changes</Button>
                    </Sheet.Footer>
                </form>
            {/if}
        {/if}
    </Sheet.Content>
</Sheet.Root>

<ConfirmDialog
    bind:open={disconnectOpen}
    title={`Disconnect ${disconnectTarget?.name ?? 'provider'}?`}
    description={`This removes the connection and ${modelNoun(disconnectTarget?.models.length ?? 0)} from Omni. Your account with the provider is not affected.`}
    confirmLabel="Disconnect provider"
    destructive
    errorTitle="Couldn't disconnect the provider"
    onConfirm={async () => {
        if (disconnectTarget)
            await runAction('delete', { id: disconnectTarget.id }, 'Provider disconnected')
    }} />

<ConfirmDialog
    bind:open={removeModelOpen}
    title={`Remove "${removeModelTarget?.displayName ?? 'model'}"?`}
    description="Existing chats that use this model fall back to the default model."
    confirmLabel="Remove model"
    destructive
    errorTitle="Couldn't remove the model"
    onConfirm={async () => {
        if (removeModelTarget)
            await runAction('deleteModel', { id: removeModelTarget.id }, 'Model removed')
    }} />
