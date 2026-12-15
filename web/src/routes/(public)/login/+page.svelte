<script lang="ts">
    import { enhance } from '$app/forms'
    import { AuthShell, Field, InlineAlert } from '$lib/components/app'
    import { Button } from '$lib/components/ui/button/index.js'
    import { Input } from '$lib/components/ui/input/index.js'
    import type { PageProps } from './$types.js'
    import googleIcon from '$lib/images/icons/google.svg'
    import oktaIcon from '$lib/images/icons/okta.svg'
    import microsoftIcon from '$lib/images/icons/microsoft.svg'

    let { form, data }: PageProps = $props()

    let loading = $state(false)

    const ssoEnabled = $derived(
        data.googleAuthEnabled || data.oktaAuthEnabled || data.entraAuthEnabled,
    )

    function ssoHref(path: string): string {
        return data.ssoRedirectUri
            ? `${path}?redirect_uri=${encodeURIComponent(data.ssoRedirectUri)}`
            : path
    }
</script>

<svelte:head>
    <title>Sign in - Omni</title>
</svelte:head>

<AuthShell
    footer={data.passwordAuthEnabled ? footer : undefined}
    title="Sign in to Omni"
    description={data.passwordAuthEnabled
        ? 'Use your work email and password.'
        : 'Use your work account.'}>
    {#snippet notice()}
        {#if form?.error}
            <InlineAlert tone="danger" title={form.error} />
        {:else if data.success}
            <InlineAlert tone="info" title={data.success} />
        {:else if data.error}
            <InlineAlert tone="danger" title={data.error} />
        {/if}
    {/snippet}

    {#if ssoEnabled}
        <div class="space-y-4">
            {#if data.googleAuthEnabled}
                <Button variant="outline" size="lg" class="w-full" href={ssoHref('/auth/google')}>
                    <img src={googleIcon} alt="" class="size-4" />
                    Sign in with Google
                </Button>
            {/if}
            {#if data.oktaAuthEnabled}
                <Button variant="outline" size="lg" class="w-full" href={ssoHref('/auth/okta')}>
                    <img src={oktaIcon} alt="" class="size-4" />
                    Sign in with Okta
                </Button>
            {/if}
            {#if data.entraAuthEnabled}
                <Button variant="outline" size="lg" class="w-full" href={ssoHref('/auth/entra')}>
                    <img src={microsoftIcon} alt="" class="size-4" />
                    Sign in with Microsoft
                </Button>
            {/if}
        </div>
    {/if}

    {#if data.passwordAuthEnabled}
        <form
            method="POST"
            use:enhance={() => {
                loading = true
                return async ({ result, update }) => {
                    if (result.type !== 'redirect') {
                        loading = false
                    }
                    await update()
                }
            }}
            class="space-y-4">
            <Field label="Email" id="email">
                {#snippet children({ describedBy, invalid })}
                    <Input
                        id="email"
                        name="email"
                        type="email"
                        autocomplete="email"
                        placeholder="you@company.com"
                        class="h-10"
                        value={form?.email ?? ''}
                        aria-describedby={describedBy}
                        aria-invalid={invalid}
                        required
                        disabled={loading} />
                {/snippet}
            </Field>
            <Field label="Password" id="password">
                {#snippet children({ describedBy, invalid })}
                    <Input
                        id="password"
                        name="password"
                        type="password"
                        autocomplete="current-password"
                        class="h-10"
                        aria-describedby={describedBy}
                        aria-invalid={invalid}
                        required
                        disabled={loading} />
                {/snippet}
            </Field>
            <Button type="submit" size="lg" class="w-full" disabled={loading}>
                {loading ? 'Signing in...' : 'Sign in'}
            </Button>
        </form>
    {/if}
</AuthShell>

{#snippet footer()}
    Don't have an account? <a href="/signup" class="text-link hover:underline">Sign up</a>
{/snippet}
