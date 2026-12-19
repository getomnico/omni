<script lang="ts">
    import { page } from '$app/state'
    import { KeyRound, Lock, ShieldCheck } from '@lucide/svelte'
    import { toast } from 'svelte-sonner'
    import { Button } from '$lib/components/ui/button'
    import { Input } from '$lib/components/ui/input'
    import * as Sheet from '$lib/components/ui/sheet'
    import { Switch } from '$lib/components/ui/switch'
    import {
        CopyField,
        Field,
        InlineAlert,
        PageContainer,
        PageHeader,
        Section,
        SettingRow,
        SettingRows,
        SourceLogo,
    } from '$lib/components/app'
    import { postFormAction } from '$lib/utils/form-action'
    import type { PageData } from './$types'
    import googleIcon from '$lib/images/icons/google.svg'
    import oktaIcon from '$lib/images/icons/okta.svg'
    import microsoftIcon from '$lib/images/icons/microsoft.svg'

    let { data }: { data: PageData } = $props()

    type SsoKey = 'google' | 'okta' | 'entra'

    interface SsoField {
        name: string
        label: string
        placeholder: string
        secret: boolean
    }

    interface SsoProvider {
        key: SsoKey
        name: string
        description: string
        icon: string
        /** Form action in +page.server.ts. */
        action: string
        callbackPath: string
        instructions: string
        fields: SsoField[]
        /** The saved non-secret values; empty when nothing is saved. */
        saved: Record<string, string>
        hasClientSecret: boolean
        enabled: boolean
        /** Set when the admin can see this provider but not set it up or turn it on. */
        lock?: { reason: string; action: { label: string; href: string } }
    }

    const providers = $derived<SsoProvider[]>([
        ...(data.oktaSsoAvailable
            ? [
                  {
                      key: 'okta' as const,
                      name: 'Okta',
                      description: 'Sign in with Okta single sign-on.',
                      icon: oktaIcon,
                      action: 'updateOkta',
                      callbackPath: '/auth/okta/callback',
                      instructions:
                          'Create an Okta application (Web, OIDC) and set its sign-in redirect URI to the value below.',
                      fields: [
                          {
                              name: 'oktaDomain',
                              label: 'Okta domain',
                              placeholder: 'mycompany.okta.com',
                              secret: false,
                          },
                          {
                              name: 'clientId',
                              label: 'Client ID',
                              placeholder: '0oa1b2c3d4e5f6g7h8i9',
                              secret: false,
                          },
                          {
                              name: 'clientSecret',
                              label: 'Client secret',
                              placeholder: '',
                              secret: true,
                          },
                      ],
                      saved: {
                          oktaDomain: data.okta?.oktaDomain ?? '',
                          clientId: data.okta?.clientId ?? '',
                      },
                      hasClientSecret: data.okta?.hasClientSecret ?? false,
                      enabled: data.okta?.enabled ?? false,
                      lock: data.locks.okta,
                  },
              ]
            : []),
        ...(data.entraSsoAvailable
            ? [
                  {
                      key: 'entra' as const,
                      name: 'Microsoft Entra ID',
                      description: 'Sign in with Microsoft Entra ID.',
                      icon: microsoftIcon,
                      action: 'updateEntra',
                      callbackPath: '/auth/entra/callback',
                      instructions:
                          'Register an application in Microsoft Entra ID, create a client secret, and set its redirect URI to the value below.',
                      fields: [
                          {
                              name: 'tenant',
                              label: 'Tenant ID',
                              placeholder: 'contoso.onmicrosoft.com',
                              secret: false,
                          },
                          {
                              name: 'clientId',
                              label: 'Client ID',
                              placeholder: '00000000-0000-0000-0000-000000000000',
                              secret: false,
                          },
                          {
                              name: 'clientSecret',
                              label: 'Client secret',
                              placeholder: '',
                              secret: true,
                          },
                      ],
                      saved: {
                          tenant: data.entra?.tenant ?? '',
                          clientId: data.entra?.clientId ?? '',
                      },
                      hasClientSecret: data.entra?.hasClientSecret ?? false,
                      enabled: data.entra?.enabled ?? false,
                      lock: data.locks.entra,
                  },
              ]
            : []),
        {
            key: 'google' as const,
            name: 'Google',
            description: 'Sign in with Google Workspace.',
            icon: googleIcon,
            action: 'update',
            callbackPath: '/auth/google/callback',
            instructions:
                'Create a Google Cloud project, set the OAuth consent screen to Internal, create OAuth 2.0 credentials, and add the authorized redirect URI below.',
            fields: [
                {
                    name: 'clientId',
                    label: 'Client ID',
                    placeholder: '123456789.apps.googleusercontent.com',
                    secret: false,
                },
                { name: 'clientSecret', label: 'Client secret', placeholder: '', secret: true },
            ],
            saved: { clientId: data.google.clientId },
            hasClientSecret: data.google.hasClientSecret,
            enabled: data.google.enabled,
        },
    ])

    function isConfigured(provider: SsoProvider): boolean {
        return provider.hasClientSecret && Object.values(provider.saved).every(Boolean)
    }

    let editingKey = $state<SsoKey | null>(null)
    let values = $state<Record<string, string>>({})
    let saving = $state(false)
    let formError = $state<string | null>(null)
    let switching = $state<string | null>(null)
    /** Bumped on a failed toggle so the switches remount at the saved value. */
    let switchRevision = $state(0)

    const editing = $derived(providers.find((provider) => provider.key === editingKey) ?? null)
    const open = $derived(editing !== null)

    function edit(provider: SsoProvider) {
        values = { ...provider.saved, clientSecret: '' }
        formError = null
        editingKey = provider.key
    }

    async function submit(
        provider: SsoProvider,
        fields: Record<string, string>,
        enabled: boolean,
    ): Promise<string | null> {
        const outcome = await postFormAction(provider.action, {
            ...fields,
            enabled: String(enabled),
        })
        if (!outcome.ok) return outcome.error
        toast.success('Saved')
        return null
    }

    async function save(event: SubmitEvent) {
        event.preventDefault()
        if (!editing) return
        saving = true
        formError = null
        const error = await submit(editing, values, isConfigured(editing) ? editing.enabled : true)
        saving = false
        if (error) formError = error
        else editingKey = null
    }

    async function toggle(provider: SsoProvider, enabled: boolean) {
        switching = provider.key
        const error = await submit(provider, provider.saved, enabled)
        switching = null
        if (error) {
            toast.error(error)
            switchRevision++
        }
    }

    async function toggleTwoFactorRequired(required: boolean) {
        switching = 'two-factor'
        const outcome = await postFormAction('updateTwoFactorRequirement', {
            required: String(required),
        })
        switching = null
        if (outcome.ok) toast.success('Saved')
        else {
            toast.error(outcome.error)
            switchRevision++
        }
    }

    async function togglePassword(enabled: boolean) {
        switching = 'password'
        const outcome = await postFormAction('updatePassword', { enabled: String(enabled) })
        switching = null
        if (outcome.ok) toast.success('Saved')
        else {
            toast.error(outcome.error)
            switchRevision++
        }
    }
</script>

<svelte:head>
    <title>Authentication - Settings - Omni</title>
</svelte:head>

<PageContainer width="narrow">
    <PageHeader title="Authentication" description="How people sign in to Omni." />

    <div class="space-y-10">
        <Section
            title="Sign-in methods"
            description="Changes apply the next time someone signs in.">
            <SettingRows>
                <SettingRow label="Password" description="Sign in with an email and password.">
                    {#snippet icon()}
                        <KeyRound class="text-muted-foreground size-4" aria-hidden="true" />
                    {/snippet}
                    {#key switchRevision}
                        <Switch
                            checked={data.passwordAuthEnabled}
                            disabled={switching === 'password'}
                            aria-label="Password sign-in"
                            onCheckedChange={togglePassword} />
                    {/key}
                </SettingRow>
                {#each providers as provider (provider.key)}
                    {@const configured = isConfigured(provider)}
                    <SettingRow
                        label={provider.name}
                        description={provider.lock
                            ? `${provider.description} ${provider.lock.reason}`
                            : configured
                              ? provider.description
                              : `${provider.description} Needs an OAuth client ID and secret.`}>
                        {#snippet icon()}
                            {#if provider.lock}
                                <span class="opacity-60">
                                    <SourceLogo src={provider.icon} size={4} />
                                </span>
                            {:else}
                                <SourceLogo src={provider.icon} size={4} />
                            {/if}
                        {/snippet}
                        {#if provider.lock}
                            {@const newTab = provider.lock.action.href.startsWith('http')}
                            <!-- eslint-disable svelte/no-navigation-without-resolve -- may leave the app -->
                            <Button
                                variant="outline"
                                size="sm"
                                href={provider.lock.action.href}
                                target={newTab ? '_blank' : undefined}
                                rel={newTab ? 'noopener' : undefined}>
                                <Lock aria-hidden="true" />
                                {provider.lock.action.label}
                            </Button>
                            <!-- eslint-enable svelte/no-navigation-without-resolve -->
                            {#if provider.enabled}
                                {#key switchRevision}
                                    <Switch
                                        checked={provider.enabled}
                                        disabled={switching === provider.key}
                                        aria-label={`${provider.name} sign-in`}
                                        onCheckedChange={(checked) => toggle(provider, checked)} />
                                {/key}
                            {/if}
                        {:else if configured}
                            <Button variant="outline" size="sm" onclick={() => edit(provider)}>
                                Edit
                            </Button>
                            {#key switchRevision}
                                <Switch
                                    checked={provider.enabled}
                                    disabled={switching === provider.key}
                                    aria-label={`${provider.name} sign-in`}
                                    onCheckedChange={(checked) => toggle(provider, checked)} />
                            {/key}
                        {:else}
                            <Button variant="outline" size="sm" onclick={() => edit(provider)}>
                                Set up
                            </Button>
                        {/if}
                    </SettingRow>
                {/each}
            </SettingRows>
        </Section>

        <Section
            title="Two-step verification"
            description="Google, Okta and Microsoft sign-ins rely on the identity provider's own MFA.">
            <SettingRows>
                <SettingRow
                    label="Require two-step verification"
                    description="People who sign in with a password or email link must add an authenticator app or a passkey before they can use Omni. That includes you, if you haven't added one.">
                    {#snippet icon()}
                        <ShieldCheck class="text-muted-foreground size-4" aria-hidden="true" />
                    {/snippet}
                    {#key switchRevision}
                        <Switch
                            checked={data.twoFactorRequired}
                            disabled={switching === 'two-factor'}
                            aria-label="Require two-step verification"
                            onCheckedChange={toggleTwoFactorRequired} />
                    {/key}
                </SettingRow>
            </SettingRows>
        </Section>
    </div>
</PageContainer>

<Sheet.Root
    {open}
    onOpenChange={(next) => {
        if (!next) editingKey = null
    }}>
    <Sheet.Content
        onOpenAutoFocus={(event) => {
            event.preventDefault()
            const first = editing?.fields[0]
            if (first) document.getElementById(`sso-${first.name}`)?.focus()
        }}>
        {#if editing}
            <form class="flex min-h-0 flex-1 flex-col" onsubmit={save}>
                <Sheet.Header>
                    <Sheet.Title class="flex items-center gap-3 text-lg font-semibold">
                        <SourceLogo src={editing.icon} size={5} />
                        {isConfigured(editing) ? `Edit ${editing.name}` : `Set up ${editing.name}`}
                    </Sheet.Title>
                </Sheet.Header>
                <Sheet.Body>
                    {#if formError}
                        <InlineAlert tone="danger" title="Couldn't save" description={formError} />
                    {/if}
                    <Section title="1. Register the app" description={editing.instructions}>
                        <Field label="Redirect URI" id="redirect-uri">
                            {#snippet children()}
                                <CopyField
                                    id="redirect-uri"
                                    label="Redirect URI"
                                    value={`${page.url.origin}${editing.callbackPath}`} />
                            {/snippet}
                        </Field>
                    </Section>
                    <Section title="2. Paste credentials">
                        <div class="space-y-4">
                            {#each editing.fields as field (field.name)}
                                <Field
                                    label={field.label}
                                    id={`sso-${field.name}`}
                                    help={field.secret && editing.hasClientSecret
                                        ? 'Leave empty to keep the saved secret.'
                                        : undefined}>
                                    {#snippet children({ describedBy })}
                                        <Input
                                            id={`sso-${field.name}`}
                                            bind:value={values[field.name]}
                                            type={field.secret ? 'password' : 'text'}
                                            autocomplete="off"
                                            aria-describedby={describedBy}
                                            placeholder={field.secret && editing.hasClientSecret
                                                ? '••••••••'
                                                : field.placeholder}
                                            required={!field.secret || !editing.hasClientSecret} />
                                    {/snippet}
                                </Field>
                            {/each}
                        </div>
                    </Section>
                </Sheet.Body>
                <Sheet.Footer>
                    <Button variant="outline" onclick={() => (editingKey = null)}>Cancel</Button>
                    <Button type="submit" loading={saving}>
                        {isConfigured(editing) ? 'Save changes' : `Enable ${editing.name}`}
                    </Button>
                </Sheet.Footer>
            </form>
        {/if}
    </Sheet.Content>
</Sheet.Root>
