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

    function getPasswordStrength(password: string): {
        strength: number
        label: string
        color: string
    } {
        if (!password) return { strength: 0, label: '', color: '' }

        let strength = 0
        if (password.length >= 8) strength += 1
        if (password.length >= 12) strength += 1
        if (/[a-z]/.test(password) && /[A-Z]/.test(password)) strength += 1
        if (/\d/.test(password)) strength += 1
        if (/[^a-zA-Z0-9]/.test(password)) strength += 1

        if (strength <= 2) return { strength, label: 'Weak', color: 'text-danger-foreground' }
        if (strength <= 3) return { strength, label: 'Medium', color: 'text-warning-foreground' }
        return { strength, label: 'Strong', color: 'text-success-foreground' }
    }

    let passwordStrength = $derived(getPasswordStrength(newPassword))
</script>

<svelte:head>
    <title>Change password - Omni</title>
</svelte:head>

<AuthShell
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
                {#if newPassword}
                    <div class="flex items-center gap-2 text-sm">
                        <div class="bg-muted h-1.5 flex-1 overflow-hidden rounded-sm">
                            <div
                                class="bg-primary h-full transition-[width] duration-150"
                                style="width: {(passwordStrength.strength / 5) * 100}%">
                            </div>
                        </div>
                        <span class={passwordStrength.color}>{passwordStrength.label}</span>
                    </div>
                {/if}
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

    {#snippet footer()}
        {#if !data.mustChangePassword}
            <a href="/" class="text-link hover:underline">Cancel</a>
        {/if}
    {/snippet}
</AuthShell>
