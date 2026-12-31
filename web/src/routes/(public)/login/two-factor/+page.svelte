<script lang="ts">
    import { enhance } from '$app/forms'
    import { goto } from '$app/navigation'
    import { KeyRound } from '@lucide/svelte'
    import { AuthShell, Field, InlineAlert } from '$lib/components/app'
    import { Button } from '$lib/components/ui/button/index.js'
    import { Input } from '$lib/components/ui/input/index.js'
    import { signInWithPasskey } from '$lib/passkeys'
    import type { PageProps } from './$types'

    const { data, form }: PageProps = $props()

    let loading = $state(false)
    let passkeyLoading = $state(false)
    let passkeyError = $state<string | null>(null)
    let useRecoveryCode = $state(false)

    const showCodeForm = $derived(data.totp || useRecoveryCode)
    const description = $derived(
        useRecoveryCode
            ? 'Enter one of the recovery codes you saved. Each code works once.'
            : data.totp
              ? 'Enter the 6-digit code from your authenticator app.'
              : 'Use the passkey you set up for your account.',
    )

    async function usePasskey() {
        passkeyLoading = true
        passkeyError = null
        const outcome = await signInWithPasskey('second-factor')
        if (outcome.ok) {
            await goto(outcome.value.redirectTo, { invalidateAll: true })
            return
        }
        passkeyLoading = false
        passkeyError = outcome.error
    }
</script>

<svelte:head>
    <title>Two-step verification - Omni</title>
</svelte:head>

<AuthShell title="Two-step verification" {description}>
    {#snippet notice()}
        {#if passkeyError}
            <InlineAlert tone="danger" title={passkeyError} />
        {:else if form?.error}
            <InlineAlert tone="danger" title={form.error} />
        {/if}
    {/snippet}

    {#if showCodeForm}
        <form
            method="POST"
            action="?/verify"
            class="space-y-4"
            use:enhance={() => {
                loading = true
                return async ({ result, update }) => {
                    if (result.type !== 'redirect') loading = false
                    await update()
                }
            }}>
            {#key useRecoveryCode}
                <Field label={useRecoveryCode ? 'Recovery code' : 'Code'} id="code">
                    {#snippet children({ describedBy, invalid })}
                        <Input
                            id="code"
                            name="code"
                            class="h-10 font-mono tracking-widest"
                            inputmode={useRecoveryCode ? 'text' : 'numeric'}
                            autocomplete="one-time-code"
                            placeholder={useRecoveryCode ? 'xxxxx-xxxxx' : '123456'}
                            maxlength={useRecoveryCode ? 16 : 7}
                            aria-describedby={describedBy}
                            aria-invalid={invalid}
                            autofocus
                            required
                            disabled={loading} />
                    {/snippet}
                </Field>
            {/key}
            <Button type="submit" size="lg" class="w-full cursor-pointer" disabled={loading}>
                {loading ? 'Checking...' : 'Verify'}
            </Button>
        </form>
    {/if}

    {#if data.passkeys && !useRecoveryCode}
        <Button
            variant={data.totp ? 'outline' : 'default'}
            size="lg"
            class="w-full cursor-pointer"
            disabled={passkeyLoading || loading}
            onclick={usePasskey}>
            <KeyRound class="size-4" aria-hidden="true" />
            {passkeyLoading ? 'Waiting for your passkey...' : 'Use a passkey'}
        </Button>
    {/if}

    {#snippet footer()}
        <span class="flex flex-wrap gap-x-4 gap-y-1">
            <button
                type="button"
                class="text-link cursor-pointer hover:underline"
                onclick={() => (useRecoveryCode = !useRecoveryCode)}>
                {useRecoveryCode ? 'Use your authenticator or passkey' : 'Use a recovery code'}
            </button>
            <a href="/login" class="text-link hover:underline">Cancel</a>
        </span>
    {/snippet}
</AuthShell>
