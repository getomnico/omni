<script lang="ts">
    import { enhance } from '$app/forms'
    import { Button } from '$lib/components/ui/button'
    import { Input } from '$lib/components/ui/input'
    import { Label } from '$lib/components/ui/label'
    import * as Alert from '$lib/components/ui/alert'
    import * as Dialog from '$lib/components/ui/dialog'
    import * as Select from '$lib/components/ui/select'
    import * as Tooltip from '$lib/components/ui/tooltip'
    import { CircleAlert, Info, Loader2 } from '@lucide/svelte'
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

    function successMessage(resultData: unknown): string {
        if (resultData && typeof resultData === 'object' && 'message' in resultData) {
            const message = resultData.message
            if (typeof message === 'string') return message
        }
        return 'Provider saved'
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

<Dialog.Root bind:open>
    <Dialog.Content class="max-h-[90vh] overflow-y-auto sm:max-w-lg">
        <Dialog.Header>
            <Dialog.Title
                >{editMode ? 'Edit' : 'Connect'}
                {LLM_PROVIDER_META[formState.providerType].label}</Dialog.Title>
            <Dialog.Description>
                {editMode
                    ? 'Update the connection configuration'
                    : LLM_PROVIDER_META[formState.providerType].description}
            </Dialog.Description>
        </Dialog.Header>
        <form
            id="llm-provider-form"
            method="POST"
            action={`${actionPath}?/${editMode ? 'edit' : 'add'}`}
            use:enhance={() => {
                isSubmitting = true
                connectionError = null
                return async ({ result, update }) => {
                    isSubmitting = false
                    if (result.type === 'success') {
                        await update()
                        open = false
                        toast.success(successMessage(result.data))
                        onSaved?.()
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
                        oninput={() => (connectionError = null)}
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
                        oninput={() => (connectionError = null)}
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
                        oninput={() => (connectionError = null)}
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
                        oninput={() => (connectionError = null)}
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
            {#if connectionError}
                {@const connectionResult = connectionError}
                <Alert.Root variant="destructive"
                    ><CircleAlert class="h-4 w-4" /><Tooltip.Provider delayDuration={300}
                        ><Tooltip.Root
                            ><Tooltip.Trigger
                                >{#snippet child({ props })}<Alert.Title
                                        {...props}
                                        class="cursor-help">{connectionResult.message}</Alert.Title
                                    >{/snippet}</Tooltip.Trigger
                            ><Tooltip.Content class="max-w-sm break-words"
                                >{connectionResult.message}</Tooltip.Content
                            ></Tooltip.Root
                        ></Tooltip.Provider
                    >{#if connectionResult.detail}<Alert.Description
                            >{connectionResult.detail}</Alert.Description
                        >{/if}</Alert.Root>
            {/if}
        </form>
        <Dialog.Footer>
            <Button
                variant="outline"
                type="button"
                class="cursor-pointer"
                onclick={() => (open = false)}>Cancel</Button>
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
