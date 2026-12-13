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
    import {
        Check,
        CircleAlert,
        CircleCheck,
        ChevronsUpDown,
        Info,
        Loader2,
        MoreHorizontal,
        Pencil,
        Plus,
        Server,
        Trash2,
        TriangleAlert,
    } from '@lucide/svelte'
    import { toast } from 'svelte-sonner'
    import { MODEL_TIERS, MODEL_TIER_LABELS, type ModelTier } from '$lib/model-selection'
    import type { ActionResult } from '@sveltejs/kit'
    import type { PageData } from './$types'
    import anthropicIcon from '$lib/images/icons/anthropic.svg'
    import openaiIcon from '$lib/images/icons/openai.svg'
    import awsIcon from '$lib/images/icons/aws.svg'
    import geminiIcon from '$lib/images/icons/gemini.svg'
    import azureIcon from '$lib/images/icons/azure.svg'
    import googleIcon from '$lib/images/icons/google.svg'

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
    type Problem =
        | { kind: 'connection'; key: string; provider: Provider; failure: ConnectionFailure }
        | { kind: 'tier'; key: string; provider: Provider; model: Model }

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
        'anthropic',
        'openai',
        'gemini',
        'azure_foundry',
        'bedrock',
        'vertex_ai',
        'openai_compatible',
    ]
    const multiInstanceTypes: ProviderType[] = ['openai_compatible']
    const visionModeOptions = [
        { value: 'auto', label: 'Auto-detect' },
        { value: 'on', label: 'Always allow image input' },
        { value: 'off', label: 'Never allow image input' },
    ]
    const assignedRoles: { role: AssignedRole; title: string; hint: string }[] = [
        { role: 'default', title: 'Default model', hint: 'Chat and agent responses' },
        { role: 'secondary', title: 'Secondary model', hint: 'Quick, lightweight tasks' },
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

    let rolePickerOpen = $state<AssignedRole | null>(null)
    let modelListProviderId = $state<string | null>(null)
    let modelListSearch = $state('')
    let modelDeleteForm = $state<HTMLFormElement | null>(null)
    let modelDeleteId = $state<string | null>(null)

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

    let confirmDialogOpen = $state(false)
    let confirmTitle = $state('')
    let confirmDescription = $state('')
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
    let roleHolders = $derived<Record<AssignedRole, { provider: Provider; model: Model } | null>>({
        default: allModels.find(({ model }) => model.isDefault) ?? null,
        secondary: allModels.find(({ model }) => model.isSecondary) ?? null,
    })
    let problems = $derived<Problem[]>([
        ...data.providers
            .filter((provider) => provider.id in connectionErrors)
            .map((provider) => ({
                kind: 'connection' as const,
                key: `connection-${provider.id}`,
                provider,
                failure: connectionErrors[provider.id],
            })),
        ...allModels
            .filter(({ model }) => model.routing !== null && model.routing.routingTier === null)
            .map(({ provider, model }) => ({
                kind: 'tier' as const,
                key: `tier-${model.id}`,
                provider,
                model,
            })),
    ])
    let hasConnectionError = $derived(problems.some((problem) => problem.kind === 'connection'))
    let modelListProvider = $derived(
        data.providers.find((provider) => provider.id === modelListProviderId) ?? null,
    )
    let modelListModels = $derived.by(() => {
        const models = modelListProvider?.models ?? []
        const query = modelListSearch.trim().toLowerCase()
        if (!query) return models
        return models.filter((model) =>
            `${model.displayName} ${model.modelId}`.toLowerCase().includes(query),
        )
    })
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

    function requestConfirm(title: string, description: string, form: HTMLFormElement) {
        confirmTitle = title
        confirmDescription = description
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

    function connectionSummary(provider: Provider): string {
        const apiUrl = provider.config.apiUrl
        if (
            provider.providerType === 'openai_compatible' &&
            typeof apiUrl === 'string' &&
            URL.canParse(apiUrl)
        )
            return `OpenAI-compatible API at ${new URL(apiUrl).host}`
        return providerMeta[provider.providerType as ProviderType].description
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

    function modelCountLabel(provider: Provider): string {
        const count = provider.models.length
        return count === 1 ? 'View 1 model' : `View ${count} models`
    }

    async function postAction(action: string, fields: Record<string, string>): Promise<void> {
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
            toast.success(actionMessage(result.data, 'message', 'Saved'))
        } else if (result.type === 'failure') {
            toast.error(actionMessage(result.data, 'error', 'Something went wrong'))
        } else {
            toast.error('Something went wrong')
        }
    }

    async function assignRole(role: AssignedRole, modelId: string | null) {
        rolePickerOpen = null
        const current = roleHolders[role]
        if (modelId === (current?.model.id ?? null)) return
        if (modelId) await postAction('setModelRole', { id: modelId, role })
        else if (current)
            await postAction('setModelRole', { id: current.model.id, role: 'unassigned' })
    }

    function openModelList(provider: Provider) {
        modelListSearch = ''
        modelListProviderId = provider.id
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

    function openAddModelDialog(providerId: string) {
        modelListProviderId = null
        modelFormState = { ...emptyModelForm, providerId }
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
    <div class="mx-auto max-w-[1160px] space-y-8">
        <header class="flex flex-col gap-5 sm:flex-row sm:items-start sm:justify-between">
            <div>
                <h1 class="text-3xl font-semibold tracking-tight">LLM Providers</h1>
                <p class="text-muted-foreground mt-2 text-base">
                    Manage the providers and models Omni can use.
                </p>
            </div>
            <Button onclick={openProviderPicker} class="cursor-pointer gap-2 sm:mt-1">
                <Plus class="h-4 w-4" />
                Connect provider
            </Button>
        </header>

        {#if connectedProviders.length > 0}
            {#if problems.length > 0}
                <section
                    aria-label="Needs attention"
                    class={`bg-card divide-y rounded-xl border ${hasConnectionError ? 'border-destructive' : ''}`}>
                    {#each problems as problem (problem.key)}
                        <div class="flex items-center gap-3 py-3 pr-3 pl-4">
                            {#if problem.kind === 'connection'}
                                <TriangleAlert class="text-destructive h-4 w-4 shrink-0" />
                                <p class="min-w-0 flex-1 text-sm" title={problem.failure.detail}>
                                    <span class="font-semibold">{problem.provider.name}</span>
                                    can't connect. {connectionFailureReason(problem.failure)}
                                </p>
                                <Button
                                    variant="outline"
                                    size="sm"
                                    class="shrink-0 cursor-pointer"
                                    onclick={() => openEditDialog(problem.provider)}>
                                    Edit connection
                                </Button>
                            {:else}
                                <Info class="text-muted-foreground h-4 w-4 shrink-0" />
                                <p class="min-w-0 flex-1 text-sm">
                                    <span class="font-semibold">{problem.model.displayName}</span>
                                    on {problem.provider.name} needs a tier before Auto can use it.
                                </p>
                                <DropdownMenu.Root>
                                    <DropdownMenu.Trigger>
                                        {#snippet child({ props })}
                                            <Button
                                                {...props}
                                                variant="outline"
                                                size="sm"
                                                class="shrink-0 cursor-pointer">
                                                Set a tier
                                            </Button>
                                        {/snippet}
                                    </DropdownMenu.Trigger>
                                    <DropdownMenu.Content align="end" class="w-36">
                                        {#each MODEL_TIERS as tier (tier)}
                                            <DropdownMenu.Item
                                                class="cursor-pointer"
                                                onclick={() =>
                                                    postAction('setModelTier', {
                                                        id: problem.model.id,
                                                        tier,
                                                    })}>
                                                {MODEL_TIER_LABELS[tier]}
                                            </DropdownMenu.Item>
                                        {/each}
                                    </DropdownMenu.Content>
                                </DropdownMenu.Root>
                            {/if}
                        </div>
                    {/each}
                </section>
            {/if}

            {#if allModels.length > 0}
                <section aria-labelledby="models-in-use">
                    <h2 id="models-in-use" class="mb-3 text-base font-semibold">
                        Models Omni uses
                    </h2>
                    <div class="bg-card divide-y rounded-xl border">
                        {#each assignedRoles as { role, title, hint } (role)}
                            {@const holder = roleHolders[role]}
                            <div
                                class="flex flex-col gap-3 px-4 py-4 sm:flex-row sm:items-center sm:gap-4">
                                <div class="min-w-0 flex-1">
                                    <p class="text-sm font-semibold">{title}</p>
                                    <p class="text-muted-foreground text-sm">{hint}</p>
                                </div>
                                <Popover.Root
                                    open={rolePickerOpen === role}
                                    onOpenChange={(open) => (rolePickerOpen = open ? role : null)}>
                                    <Popover.Trigger
                                        aria-label={`Change the ${title.toLowerCase()}`}
                                        class="bg-background hover:bg-muted/60 flex h-10 w-full cursor-pointer items-center gap-2.5 rounded-lg border px-2.5 text-left text-sm sm:w-[340px]">
                                        {#if holder}
                                            {@render providerLogo(holder.provider, 'sm')}
                                            <span class="min-w-0 flex-1 truncate font-medium"
                                                >{holder.model.displayName}</span>
                                            <span class="text-muted-foreground shrink-0 text-xs"
                                                >{holder.provider.name}</span>
                                        {:else}
                                            <span class="text-muted-foreground min-w-0 flex-1"
                                                >{role === 'secondary'
                                                    ? 'Same as the default model'
                                                    : 'Choose a model'}</span>
                                        {/if}
                                        <ChevronsUpDown
                                            class="text-muted-foreground h-4 w-4 shrink-0" />
                                    </Popover.Trigger>
                                    <Popover.Content
                                        class="w-[var(--bits-popover-anchor-width)] p-0"
                                        align="end">
                                        <Command.Root>
                                            <Command.Input placeholder="Search models" />
                                            <Command.List>
                                                <Command.Empty>No models found.</Command.Empty>
                                                {#if role === 'secondary'}
                                                    <Command.Group>
                                                        <Command.Item
                                                            value="same as the default model"
                                                            class="cursor-pointer"
                                                            onSelect={() => assignRole(role, null)}>
                                                            <span class="flex-1"
                                                                >Same as the default model</span>
                                                            {#if !holder}<Check
                                                                    class="h-4 w-4" />{/if}
                                                        </Command.Item>
                                                    </Command.Group>
                                                {/if}
                                                {#each data.providers as provider (provider.id)}
                                                    {@const choices =
                                                        role === 'secondary'
                                                            ? provider.models.filter(
                                                                  (model) => !model.isDefault,
                                                              )
                                                            : provider.models}
                                                    {#if choices.length > 0}
                                                        <Command.Group heading={provider.name}>
                                                            {#each choices as model (model.id)}
                                                                <Command.Item
                                                                    value={`${model.displayName} ${model.modelId} ${provider.name}`}
                                                                    class="cursor-pointer"
                                                                    onSelect={() =>
                                                                        assignRole(role, model.id)}>
                                                                    <span
                                                                        class="min-w-0 flex-1 truncate"
                                                                        >{model.displayName}</span>
                                                                    {#if holder?.model.id === model.id}<Check
                                                                            class="h-4 w-4" />{/if}
                                                                </Command.Item>
                                                            {/each}
                                                        </Command.Group>
                                                    {/if}
                                                {/each}
                                            </Command.List>
                                        </Command.Root>
                                    </Popover.Content>
                                </Popover.Root>
                            </div>
                        {/each}
                    </div>
                </section>
            {/if}

            <section aria-labelledby="providers-heading">
                <h2 id="providers-heading" class="mb-3 text-base font-semibold">Providers</h2>
                <div class="grid grid-cols-1 gap-4 lg:grid-cols-2">
                    {#each connectedProviders as { provider } (provider.id)}
                        <article
                            class="bg-card rounded-xl border px-[18px] pt-[18px] pb-3.5"
                            aria-labelledby={`provider-${provider.id}`}>
                            <div class="flex items-start gap-3.5">
                                {@render providerLogo(provider, 'lg')}
                                <div class="min-w-0 flex-1 pt-px">
                                    <h3
                                        id={`provider-${provider.id}`}
                                        class="truncate text-base font-semibold">
                                        {provider.name}
                                    </h3>
                                    {#if provider.id in connectionErrors}
                                        <p class="text-destructive text-sm">Can't connect</p>
                                    {:else}
                                        <p class="text-muted-foreground truncate text-sm">
                                            {connectionSummary(provider)}
                                        </p>
                                    {/if}
                                </div>
                                <DropdownMenu.Root>
                                    <DropdownMenu.Trigger>
                                        {#snippet child({ props })}
                                            <Button
                                                {...props}
                                                variant="ghost"
                                                size="icon"
                                                class="text-muted-foreground hover:text-foreground -mt-1 -mr-2 h-9 w-9 shrink-0 cursor-pointer"
                                                aria-label={`Actions for ${provider.name}`}>
                                                <MoreHorizontal class="h-5 w-5" />
                                            </Button>
                                        {/snippet}
                                    </DropdownMenu.Trigger>
                                    <DropdownMenu.Content align="end" class="w-44">
                                        <DropdownMenu.Item
                                            class="cursor-pointer"
                                            onclick={() => openEditDialog(provider)}>
                                            <Pencil class="mr-2 h-4 w-4" />
                                            Edit connection
                                        </DropdownMenu.Item>
                                        <DropdownMenu.Item
                                            class="text-destructive hover:text-destructive focus:text-destructive cursor-pointer"
                                            onclick={() =>
                                                requestConfirm(
                                                    'Remove provider',
                                                    `Are you sure you want to remove "${provider.name}" and all its models? This action cannot be undone.`,
                                                    providerDeleteForms[provider.id],
                                                )}>
                                            <Trash2 class="mr-2 h-4 w-4" />
                                            Remove provider
                                        </DropdownMenu.Item>
                                    </DropdownMenu.Content>
                                </DropdownMenu.Root>
                            </div>
                            <div class="mt-4 flex items-center justify-between gap-3">
                                {#if provider.models.length > 0}
                                    <button
                                        type="button"
                                        class="text-primary cursor-pointer text-sm font-medium hover:underline"
                                        onclick={() => openModelList(provider)}>
                                        {modelCountLabel(provider)}
                                    </button>
                                {:else}
                                    <span class="text-muted-foreground text-sm">No models yet</span>
                                {/if}
                                <Button
                                    variant="outline"
                                    size="sm"
                                    class="cursor-pointer gap-1.5"
                                    onclick={() => openAddModelDialog(provider.id)}>
                                    <Plus class="h-4 w-4" />
                                    Add model
                                </Button>
                            </div>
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
                                                'Provider deleted',
                                            ),
                                        )
                                    else if (result.type === 'failure')
                                        toast.error(
                                            actionMessage(
                                                result.data,
                                                'error',
                                                'Could not remove provider',
                                            ),
                                        )
                                }}
                            class="hidden"
                            bind:this={providerDeleteForms[provider.id]}>
                            <input type="hidden" name="id" value={provider.id} />
                        </form>
                    {/each}
                </div>
            </section>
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
    <Dialog.Content class="sm:max-w-xl">
        <Dialog.Header>
            <Dialog.Title>Connect a provider</Dialog.Title>
            <Dialog.Description>Choose a provider to configure.</Dialog.Description>
        </Dialog.Header>
        <div class="grid auto-rows-fr gap-3 sm:grid-cols-2">
            {#each unconfiguredTypes as type (type)}
                {@const meta = providerMeta[type]}
                <button
                    type="button"
                    class="bg-card hover:bg-muted/60 flex h-full cursor-pointer items-start gap-3 rounded-xl border p-4 text-left transition-colors"
                    onclick={() => openSetupDialog(type)}>
                    {#if meta.icon}
                        <img src={meta.icon} alt="" class="h-8 w-8 object-contain" />
                    {:else}
                        <Server class="text-muted-foreground mt-1 h-7 w-7" />
                    {/if}
                    <span class="min-w-0">
                        <span class="block text-sm font-semibold">{meta.label}</span>
                        <span class="text-muted-foreground mt-1 block text-xs leading-5"
                            >{meta.description}</span>
                    </span>
                </button>
            {:else}
                <p class="text-muted-foreground col-span-full py-4 text-sm">
                    All built-in providers are already connected.
                </p>
            {/each}
        </div>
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

<!-- Model list dialog -->
<Dialog.Root
    open={modelListProvider !== null}
    onOpenChange={(open) => {
        if (!open) modelListProviderId = null
    }}>
    <Dialog.Content class="gap-0 overflow-hidden p-0 sm:max-w-lg">
        {#if modelListProvider}
            {@const provider = modelListProvider}
            <div class="flex items-center gap-3.5 py-4 pr-14 pl-5">
                {@render providerLogo(provider, 'lg')}
                <div class="min-w-0 flex-1">
                    <Dialog.Title class="truncate">{provider.name}</Dialog.Title>
                    <Dialog.Description class="mt-0.5">
                        {provider.models.length}
                        {provider.models.length === 1 ? 'model' : 'models'}
                    </Dialog.Description>
                </div>
                <Button
                    variant="outline"
                    size="sm"
                    class="shrink-0 cursor-pointer gap-1.5"
                    onclick={() => openAddModelDialog(provider.id)}>
                    <Plus class="h-4 w-4" />
                    Add model
                </Button>
            </div>
            {#if provider.models.length > 8}
                <div class="px-5 pb-3.5">
                    <Input
                        bind:value={modelListSearch}
                        placeholder="Filter models"
                        aria-label="Filter models" />
                </div>
            {/if}
            <ul class="max-h-[60vh] divide-y overflow-y-auto border-t">
                {#each modelListModels as model (model.id)}
                    <li class="flex min-h-11 items-center gap-3 py-1 pr-2 pl-5">
                        <div class="min-w-0 flex-1">
                            <p class="truncate text-sm font-medium">{model.displayName}</p>
                            {#if model.modelId !== model.displayName}
                                <p class="text-muted-foreground truncate font-mono text-xs">
                                    {model.modelId}
                                </p>
                            {/if}
                        </div>
                        {#if model.isDefault || model.isSecondary}
                            <span class="text-muted-foreground shrink-0 text-xs">
                                {model.isDefault && model.isSecondary
                                    ? 'Default and secondary'
                                    : model.isDefault
                                      ? 'Default'
                                      : 'Secondary'}
                            </span>
                        {/if}
                        <DropdownMenu.Root>
                            <DropdownMenu.Trigger>
                                {#snippet child({ props })}
                                    <Button
                                        {...props}
                                        variant="ghost"
                                        size="icon"
                                        class="text-muted-foreground hover:text-foreground h-8 w-8 shrink-0 cursor-pointer"
                                        aria-label={`Actions for ${model.displayName}`}>
                                        <MoreHorizontal class="h-4 w-4" />
                                    </Button>
                                {/snippet}
                            </DropdownMenu.Trigger>
                            <DropdownMenu.Content align="end" class="w-44">
                                <DropdownMenu.Item
                                    class="text-destructive hover:text-destructive focus:text-destructive cursor-pointer"
                                    onclick={() => requestModelDelete(model)}>
                                    <Trash2 class="mr-2 h-4 w-4" />
                                    Remove model
                                </DropdownMenu.Item>
                            </DropdownMenu.Content>
                        </DropdownMenu.Root>
                    </li>
                {:else}
                    <li class="text-muted-foreground px-5 py-6 text-sm">No models found.</li>
                {/each}
            </ul>
        {/if}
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

{#snippet providerLogo(provider: Provider, size: 'sm' | 'lg')}
    {@const icon = providerMeta[provider.providerType as ProviderType].icon}
    <span
        class={`flex shrink-0 items-center justify-center border bg-white text-slate-600 ${size === 'lg' ? 'h-10 w-10 rounded-[10px]' : 'h-[22px] w-[22px] rounded-md'}`}>
        {#if icon}
            <img
                src={icon}
                alt=""
                class={`object-contain ${size === 'lg' ? 'h-6 w-6' : 'h-3.5 w-3.5'}`} />
        {:else}
            <Server class={size === 'lg' ? 'h-5 w-5' : 'h-3.5 w-3.5'} />
        {/if}
    </span>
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
                onclick={() => confirmFormRef?.requestSubmit()}>Remove</AlertDialog.Action
            ></AlertDialog.Footer>
    </AlertDialog.Content>
</AlertDialog.Root>
