<script lang="ts">
    import { enhance } from '$app/forms'
    import { Button } from '$lib/components/ui/button'
    import { Input } from '$lib/components/ui/input'
    import * as Select from '$lib/components/ui/select'
    import * as Sheet from '$lib/components/ui/sheet'
    import { Field, InlineAlert, SourceLogo } from '$lib/components/app'
    import { Server } from '@lucide/svelte'
    import { toast } from 'svelte-sonner'
    import { untrack } from 'svelte'
    import {
        LLM_PROVIDER_META,
        type LlmProviderFormState,
        type LlmProviderType,
    } from '$lib/llm-providers'

    interface Props {
        open: boolean
        /** The form's values when it opens. */
        initial: LlmProviderFormState
        editMode: boolean
        /** Whether the provider being edited already has a stored API key. */
        hasApiKey: boolean
        /** The page whose `add` and `edit` actions save the provider. Empty for the current page. */
        actionPath?: string
        onSaved?: () => void
    }

    let {
        open = $bindable(),
        initial,
        editMode,
        hasApiKey: editingHasApiKey,
        actionPath = '',
        onSaved,
    }: Props = $props()

    interface ConnectionError {
        message: string
        detail: string | null
    }

    const visionModeOptions = [
        { value: 'auto', label: 'Auto-detect' },
        { value: 'on', label: 'Always allow image input' },
        { value: 'off', label: 'Never allow image input' },
    ]

    let formState = $state<LlmProviderFormState>(untrack(() => ({ ...initial })))
    let isSubmitting = $state(false)
    let connectionError = $state<ConnectionError | null>(null)

    $effect(() => {
        if (open) {
            formState = { ...initial }
            connectionError = null
        }
    })

    function setConnectionError(resultData: unknown, fallback: string) {
        const result = resultData as
            | {
                  error?: string
                  detail?: string | null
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
            detail: [result?.detail, details.join(' · ')].filter(Boolean).join('\n') || null,
        }
    }

    const showApiKey = (type: LlmProviderType) =>
        type === 'anthropic' ||
        type === 'openai' ||
        type === 'gemini' ||
        type === 'openai_compatible' ||
        type === 'azure_foundry'
    const showApiUrl = (type: LlmProviderType) =>
        type === 'openai_compatible' || type === 'azure_foundry'
    const apiKeyOptional = (type: LlmProviderType) =>
        type === 'openai_compatible' || type === 'azure_foundry'
    const showRegion = (type: LlmProviderType) => type === 'bedrock' || type === 'vertex_ai'
    const showProjectId = (type: LlmProviderType) => type === 'vertex_ai'
</script>

<Sheet.Root bind:open>
    <Sheet.Content>
        <form
            id="llm-provider-form"
            method="POST"
            action={`${actionPath}?/${editMode ? 'edit' : 'add'}`}
            class="flex min-h-0 flex-1 flex-col"
            use:enhance={() => {
                isSubmitting = true
                connectionError = null
                return async ({ result, update }) => {
                    isSubmitting = false
                    if (result.type === 'success') {
                        await update()
                        open = false
                        toast.success(
                            typeof result.data?.message === 'string'
                                ? result.data.message
                                : 'Saved',
                        )
                        onSaved?.()
                    } else if (result.type === 'failure')
                        setConnectionError(result.data, 'Connection failed')
                    else setConnectionError(null, 'Connection failed')
                }
            }}>
            {#if editMode}<input type="hidden" name="id" value={formState.id} />{/if}
            <input type="hidden" name="providerType" value={formState.providerType} />
            <Sheet.Header>
                <Sheet.Title class="flex items-center gap-3 text-lg font-semibold">
                    {@const icon = LLM_PROVIDER_META[formState.providerType].icon}
                    {#if icon}
                        <SourceLogo src={icon} size={5} />
                    {:else}
                        <Server class="text-muted-foreground size-5" />
                    {/if}
                    {editMode ? 'Edit' : 'Connect'}
                    {LLM_PROVIDER_META[formState.providerType].label}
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
                <Button variant="outline" onclick={() => (open = false)}>Cancel</Button>
                <Button type="submit" loading={isSubmitting}>
                    {editMode ? 'Save changes' : 'Connect'}
                </Button>
            </Sheet.Footer>
        </form>
    </Sheet.Content>
</Sheet.Root>
