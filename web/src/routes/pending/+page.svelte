<script lang="ts">
    import { AuthShell } from '$lib/components/app'
    import { Button } from '$lib/components/ui/button/index.js'

    async function logout() {
        await fetch('/logout', { method: 'POST' })
        window.location.href = '/login'
    }
</script>

<svelte:head>
    <title>Account pending - Omni</title>
</svelte:head>

<AuthShell
    title="You're waiting for approval"
    description="An admin needs to approve your account before you can use Omni.">
    <Button variant="outline" size="lg" class="w-full" onclick={logout}>Sign out</Button>
</AuthShell>
