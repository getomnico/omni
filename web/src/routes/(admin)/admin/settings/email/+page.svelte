<script lang="ts">
    import { enhance } from '$app/forms'
    import { Mail, MoreHorizontal, Pencil, Send, Server, Trash2, Zap } from '@lucide/svelte'
    import { toast } from 'svelte-sonner'
    import { Button } from '$lib/components/ui/button'
    import { Checkbox } from '$lib/components/ui/checkbox'
    import * as DropdownMenu from '$lib/components/ui/dropdown-menu'
    import { Input } from '$lib/components/ui/input'
    import * as Sheet from '$lib/components/ui/sheet'
    import {
        ConfirmDialog,
        Field,
        InlineAlert,
        List,
        ListRow,
        PageContainer,
        PageHeader,
        Section,
        SourceLogo,
        StatusBadge,
    } from '$lib/components/app'
    import { postFormAction } from '$lib/utils/form-action'
    import type { PageData } from './$types'
    import { EMAIL_PROVIDER_TYPES, EMAIL_PROVIDER_LABELS, type EmailProviderType } from '$lib/types'
    import azureIcon from '$lib/images/icons/azure.svg'

    let { data }: { data: PageData } = $props()

    type EmailProvider = PageData['providers'][number]

    interface ProviderFormState {
        id?: string
        providerType: EmailProviderType
        connectionString: string
        senderAddress: string
        apiKey: string
        fromEmail: string
        host: string
        port: string
        user: string
        password: string
        secure: boolean
    }

    const emptyForm: ProviderFormState = {
        providerType: 'acs',
        connectionString: '',
        senderAddress: '',
        apiKey: '',
        fromEmail: '',
        host: '',
        port: '',
        user: '',
        password: '',
        secure: false,
    }

    const providerDescriptions: Record<EmailProviderType, string> = {
        acs: 'Azure Communication Services',
        resend: 'the Resend API',
        smtp: 'any SMTP server',
    }

    let sheetOpen = $state(false)
    let editMode = $state(false)
    let editingHasSecret = $state(false)
    let formState = $state<ProviderFormState>({ ...emptyForm })
    let isSubmitting = $state(false)
    let formError = $state<string | null>(null)

    let testResult = $state<{ ok: boolean; message: string } | null>(null)
    let isSendingTest = $state(false)

    let removeTarget = $state<EmailProvider | null>(null)
    let removeOpen = $state(false)
    let switchTarget = $state<EmailProvider | null>(null)
    let switchOpen = $state(false)

    const providerByType = $derived(
        new Map(data.providers.map((provider) => [provider.providerType, provider])),
    )
    const hasCurrent = $derived(data.providers.some((provider) => provider.isCurrent))

    function providerConfig(provider: EmailProvider): Record<string, string> {
        return provider.config as Record<string, string>
    }

    function meta(provider: EmailProvider): string {
        const config = providerConfig(provider)
        switch (provider.providerType as EmailProviderType) {
            case 'acs':
                return config.senderAddress ? `Sender ${config.senderAddress}` : 'No sender set'
            case 'resend':
                return config.fromEmail ? `From ${config.fromEmail}` : 'No from address set'
            case 'smtp':
                return [config.host, config.fromEmail ? `From ${config.fromEmail}` : null]
                    .filter(Boolean)
                    .join(' · ')
        }
    }

    function openSetup(type: EmailProviderType) {
        editMode = false
        editingHasSecret = false
        formError = null
        formState = { ...emptyForm, providerType: type }
        sheetOpen = true
    }

    function openEdit(provider: EmailProvider) {
        const config = providerConfig(provider)
        editMode = true
        editingHasSecret = provider.hasSecret
        formError = null
        formState = {
            id: provider.id,
            providerType: provider.providerType as EmailProviderType,
            connectionString: '',
            senderAddress: config.senderAddress || '',
            apiKey: '',
            fromEmail: config.fromEmail || '',
            host: config.host || '',
            port: config.port || '',
            user: '',
            password: '',
            secure: String(config.secure) === 'true',
        }
        sheetOpen = true
    }

    async function runAction(action: string, fields: Record<string, string>): Promise<void> {
        const outcome = await postFormAction(action, fields)
        if (!outcome.ok) throw new Error(outcome.error)
        toast.success(outcome.message ?? 'Saved')
    }

    async function sendTest() {
        isSendingTest = true
        testResult = null
        const outcome = await postFormAction('sendTest')
        testResult = outcome.ok
            ? { ok: true, message: outcome.message ?? 'Test email sent' }
            : { ok: false, message: outcome.error }
        isSendingTest = false
    }
</script>

<svelte:head>
    <title>Email - Settings - Omni</title>
</svelte:head>

{#snippet providerIcon(type: EmailProviderType)}
    {#if type === 'acs'}
        <SourceLogo src={azureIcon} size={5} />
    {:else if type === 'smtp'}
        <Server class="text-muted-foreground size-5" aria-hidden="true" />
    {:else}
        <Mail class="text-muted-foreground size-5" aria-hidden="true" />
    {/if}
{/snippet}

<PageContainer width="narrow">
    <PageHeader
        title="Email"
        description="How Omni sends invitations and sign-in links. Only one provider is used at a time." />

    <div class="space-y-10">
        {#if !hasCurrent && data.envDefault}
            <InlineAlert
                tone="info"
                title="Using the default sender"
                description={`Email is sent from ${data.envDefault.fromEmail} through ${data.envDefault.host}, as set in the server's environment. Connect a provider to use your own.`} />
        {:else if !hasCurrent}
            <InlineAlert
                tone="info"
                title="Email isn't set up"
                description="Invitations and sign-in links can't be sent until you connect a provider." />
        {/if}

        {#if testResult}
            {#if testResult.ok}
                <InlineAlert tone="info" title={testResult.message} />
            {:else}
                <InlineAlert
                    tone="danger"
                    title="Couldn't send the test email"
                    description="Check the provider's credentials and sender address."
                    details={testResult.message} />
            {/if}
        {/if}

        <Section title="Providers">
            <List label="Email providers">
                {#each EMAIL_PROVIDER_TYPES as type (type)}
                    {@const provider = providerByType.get(type)}
                    {#if provider}
                        <ListRow title={EMAIL_PROVIDER_LABELS[type]} meta={meta(provider)}>
                            {#snippet icon()}
                                {@render providerIcon(type)}
                            {/snippet}
                            {#snippet status()}
                                {#if provider.isCurrent}
                                    <StatusBadge tone="neutral" label="Current" />
                                {/if}
                            {/snippet}
                            {#snippet trailing()}
                                {#if provider.isCurrent}
                                    <Button
                                        variant="outline"
                                        size="sm"
                                        loading={isSendingTest}
                                        onclick={sendTest}>
                                        Send test email
                                    </Button>
                                {/if}
                                <DropdownMenu.Root>
                                    <DropdownMenu.Trigger>
                                        {#snippet child({ props })}
                                            <Button
                                                {...props}
                                                variant="ghost"
                                                size="icon-sm"
                                                aria-label={`Actions for ${EMAIL_PROVIDER_LABELS[type]}`}>
                                                <MoreHorizontal />
                                            </Button>
                                        {/snippet}
                                    </DropdownMenu.Trigger>
                                    <DropdownMenu.Content align="end">
                                        <DropdownMenu.Item onclick={() => openEdit(provider)}>
                                            <Pencil />
                                            Edit
                                        </DropdownMenu.Item>
                                        {#if !provider.isCurrent}
                                            <DropdownMenu.Item
                                                onclick={() => {
                                                    switchTarget = provider
                                                    switchOpen = true
                                                }}>
                                                <Zap />
                                                Use this provider
                                            </DropdownMenu.Item>
                                        {/if}
                                        <DropdownMenu.Separator />
                                        <DropdownMenu.Item
                                            variant="destructive"
                                            onclick={() => {
                                                removeTarget = provider
                                                removeOpen = true
                                            }}>
                                            <Trash2 />
                                            Remove
                                        </DropdownMenu.Item>
                                    </DropdownMenu.Content>
                                </DropdownMenu.Root>
                            {/snippet}
                        </ListRow>
                    {:else}
                        <ListRow
                            title={EMAIL_PROVIDER_LABELS[type]}
                            meta={`Send email through ${providerDescriptions[type]}.`}>
                            {#snippet icon()}
                                {@render providerIcon(type)}
                            {/snippet}
                            {#snippet trailing()}
                                <Button variant="outline" size="sm" onclick={() => openSetup(type)}>
                                    Connect
                                </Button>
                            {/snippet}
                        </ListRow>
                    {/if}
                {/each}
            </List>
        </Section>
    </div>
</PageContainer>

<Sheet.Root bind:open={sheetOpen}>
    <Sheet.Content>
        <form
            method="POST"
            action={editMode ? '?/edit' : '?/add'}
            class="flex min-h-0 flex-1 flex-col"
            use:enhance={() => {
                isSubmitting = true
                formError = null
                return async ({ result, update }) => {
                    isSubmitting = false
                    if (result.type === 'success') {
                        await update()
                        sheetOpen = false
                        toast.success(
                            typeof result.data?.message === 'string'
                                ? result.data.message
                                : 'Saved',
                        )
                    } else if (result.type === 'failure') {
                        formError =
                            typeof result.data?.error === 'string'
                                ? result.data.error
                                : "That didn't save"
                    } else {
                        formError = "That didn't save"
                    }
                }
            }}>
            {#if editMode}
                <input type="hidden" name="id" value={formState.id} />
            {/if}
            <input type="hidden" name="providerType" value={formState.providerType} />
            <Sheet.Header>
                <Sheet.Title class="flex items-center gap-3 text-lg font-semibold">
                    {@render providerIcon(formState.providerType)}
                    {editMode ? 'Edit' : 'Connect'}
                    {EMAIL_PROVIDER_LABELS[formState.providerType]}
                </Sheet.Title>
            </Sheet.Header>
            <Sheet.Body>
                {#if formError}
                    <InlineAlert tone="danger" title="Couldn't save" description={formError} />
                {/if}
                <div class="space-y-4">
                    {#if formState.providerType === 'acs'}
                        <Field
                            label="Connection string"
                            id="connectionString"
                            help={editingHasSecret
                                ? 'Leave empty to keep the saved value.'
                                : undefined}>
                            {#snippet children({ describedBy })}
                                <Input
                                    id="connectionString"
                                    name="connectionString"
                                    type="password"
                                    autocomplete="off"
                                    aria-describedby={describedBy}
                                    bind:value={formState.connectionString}
                                    placeholder={editingHasSecret
                                        ? '••••••••'
                                        : 'endpoint=https://...;accesskey=...'}
                                    required={!editMode} />
                            {/snippet}
                        </Field>
                        <Field label="Sender address" id="senderAddress">
                            {#snippet children({ describedBy })}
                                <Input
                                    id="senderAddress"
                                    name="senderAddress"
                                    type="email"
                                    aria-describedby={describedBy}
                                    bind:value={formState.senderAddress}
                                    placeholder="omni@mail.example.com"
                                    required />
                            {/snippet}
                        </Field>
                    {:else if formState.providerType === 'resend'}
                        <Field
                            label="API key"
                            id="apiKey"
                            help={editingHasSecret
                                ? 'Leave empty to keep the saved value.'
                                : undefined}>
                            {#snippet children({ describedBy })}
                                <Input
                                    id="apiKey"
                                    name="apiKey"
                                    type="password"
                                    autocomplete="off"
                                    aria-describedby={describedBy}
                                    bind:value={formState.apiKey}
                                    placeholder={editingHasSecret ? '••••••••' : 're_...'}
                                    required={!editMode} />
                            {/snippet}
                        </Field>
                        <Field label="From address" id="fromEmail">
                            {#snippet children({ describedBy })}
                                <Input
                                    id="fromEmail"
                                    name="fromEmail"
                                    aria-describedby={describedBy}
                                    bind:value={formState.fromEmail}
                                    placeholder="Omni <noreply@example.com>"
                                    required />
                            {/snippet}
                        </Field>
                    {:else}
                        <Field label="Host" id="host">
                            {#snippet children({ describedBy })}
                                <Input
                                    id="host"
                                    name="host"
                                    aria-describedby={describedBy}
                                    bind:value={formState.host}
                                    placeholder="smtp.example.com"
                                    required />
                            {/snippet}
                        </Field>
                        <Field label="Port" id="port" optional>
                            {#snippet children({ describedBy })}
                                <Input
                                    id="port"
                                    name="port"
                                    type="number"
                                    aria-describedby={describedBy}
                                    bind:value={formState.port}
                                    placeholder="587" />
                            {/snippet}
                        </Field>
                        <Field
                            label="Username"
                            id="user"
                            help={editingHasSecret
                                ? 'Leave empty to keep the saved value.'
                                : undefined}>
                            {#snippet children({ describedBy })}
                                <Input
                                    id="user"
                                    name="user"
                                    autocomplete="off"
                                    aria-describedby={describedBy}
                                    bind:value={formState.user}
                                    required={!editMode} />
                            {/snippet}
                        </Field>
                        <Field
                            label="Password"
                            id="password"
                            help={editingHasSecret
                                ? 'Leave empty to keep the saved value.'
                                : undefined}>
                            {#snippet children({ describedBy })}
                                <Input
                                    id="password"
                                    name="password"
                                    type="password"
                                    autocomplete="off"
                                    aria-describedby={describedBy}
                                    bind:value={formState.password}
                                    placeholder={editingHasSecret ? '••••••••' : undefined}
                                    required={!editMode} />
                            {/snippet}
                        </Field>
                        <div class="flex items-center gap-2">
                            <Checkbox
                                id="secure"
                                name="secure"
                                value="true"
                                checked={formState.secure}
                                onCheckedChange={(value) => (formState.secure = value === true)} />
                            <label for="secure" class="text-sm">Use TLS</label>
                        </div>
                        <Field label="From address" id="fromEmail">
                            {#snippet children({ describedBy })}
                                <Input
                                    id="fromEmail"
                                    name="fromEmail"
                                    aria-describedby={describedBy}
                                    bind:value={formState.fromEmail}
                                    placeholder="Omni <noreply@example.com>"
                                    required />
                            {/snippet}
                        </Field>
                    {/if}
                </div>
            </Sheet.Body>
            <Sheet.Footer>
                <Button variant="outline" onclick={() => (sheetOpen = false)}>Cancel</Button>
                <Button type="submit" loading={isSubmitting}>
                    {editMode ? 'Save changes' : 'Connect'}
                </Button>
            </Sheet.Footer>
        </form>
    </Sheet.Content>
</Sheet.Root>

<ConfirmDialog
    bind:open={removeOpen}
    title={`Remove ${removeTarget ? EMAIL_PROVIDER_LABELS[removeTarget.providerType as EmailProviderType] : 'provider'}?`}
    description={removeTarget?.isCurrent
        ? "Omni stops sending email until you connect or choose another provider. Saved credentials are deleted. This can't be undone."
        : "Saved credentials are deleted. This can't be undone."}
    confirmLabel="Remove provider"
    destructive
    errorTitle="Couldn't remove the provider"
    onConfirm={async () => {
        if (removeTarget) await runAction('delete', { id: removeTarget.id })
    }} />

<ConfirmDialog
    bind:open={switchOpen}
    title={`Use ${switchTarget ? EMAIL_PROVIDER_LABELS[switchTarget.providerType as EmailProviderType] : 'this provider'}?`}
    description="All future emails are sent through this provider."
    confirmLabel="Use provider"
    errorTitle="Couldn't switch the provider"
    onConfirm={async () => {
        if (switchTarget) await runAction('setCurrent', { id: switchTarget.id })
    }} />
