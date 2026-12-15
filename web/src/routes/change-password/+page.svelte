<script lang="ts">
    import { enhance } from '$app/forms'
    import { goto } from '$app/navigation'
    import { Button } from '$lib/components/ui/button'
    import { Input } from '$lib/components/ui/input'
    import { Checkbox } from '$lib/components/ui/checkbox'
    import { AuthShell, Field, InlineAlert } from '$lib/components/app'
    import { toast } from 'svelte-sonner'
    import type { PageData, ActionData } from './$types'

    let { data, form }: { data: PageData; form: ActionData } = $props()

    let isSubmitting = $state(false)
    let currentPassword = $state('')
    let newPassword = $state('')
    let confirmPassword = $state('')
    let showPassword = $state(false)
</script>

<svelte:head>
    <title>Change password - Omni</title>
</svelte:head>

<AuthShell
    footer={!data.mustChangePassword ? footer : undefined}
    title="Change your password"
    description={data.mustChangePassword
        ? 'Your account has a temporary password. Set a new one to continue.'
        : 'Choose a new password for your account.'}>
    {#snippet notice()}
        {#if form?.field === 'general' && form.error}
            <InlineAlert tone="danger" title={form.error} />
        {/if}
    {/snippet}

    <form
        method="POST"
        class="space-y-4"
        use:enhance={() => {
            isSubmitting = true
            return async ({ result, update }) => {
                if (result.type === 'success') {
                    toast.success('Password changed successfully')
                    goto('/')
                    return
                }
                await update()
                isSubmitting = false
            }
        }}>
        <Field
            label={data.mustChangePassword ? 'Temporary password' : 'Current password'}
            id="currentPassword"
            error={form?.field === 'currentPassword' ? form.error : undefined}>
            {#snippet children({ describedBy, invalid })}
                <Input
                    id="currentPassword"
                    name="currentPassword"
                    type={showPassword ? 'text' : 'password'}
                    autocomplete="current-password"
                    class="h-10"
                    aria-describedby={describedBy}
                    aria-invalid={invalid}
                    required
                    bind:value={currentPassword} />
            {/snippet}
        </Field>

        <Field
            label="New password"
            id="newPassword"
            help="At least 8 characters."
            error={form?.field === 'newPassword' ? form.error : undefined}>
            {#snippet children({ describedBy, invalid })}
                <Input
                    id="newPassword"
                    name="newPassword"
                    type={showPassword ? 'text' : 'password'}
                    autocomplete="new-password"
                    class="h-10"
                    aria-describedby={describedBy}
                    aria-invalid={invalid}
                    required
                    bind:value={newPassword} />
            {/snippet}
        </Field>

        <Field
            label="Confirm new password"
            id="confirmPassword"
            error={form?.field === 'confirmPassword' ? form.error : undefined}>
            {#snippet children({ describedBy, invalid })}
                <Input
                    id="confirmPassword"
                    name="confirmPassword"
                    type={showPassword ? 'text' : 'password'}
                    autocomplete="new-password"
                    class="h-10"
                    aria-describedby={describedBy}
                    aria-invalid={invalid}
                    required
                    bind:value={confirmPassword} />
            {/snippet}
        </Field>

        <label class="flex cursor-pointer items-center gap-2 text-sm">
            <Checkbox bind:checked={showPassword} />
            Show passwords
        </label>

        <Button type="submit" size="lg" class="w-full" disabled={isSubmitting}>
            {isSubmitting ? 'Changing password...' : 'Change password'}
        </Button>
    </form>
</AuthShell>

{#snippet footer()}
    <a href="/" class="text-link hover:underline">Cancel</a>
{/snippet}
