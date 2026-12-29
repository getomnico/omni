<script lang="ts">
    import { AuthShell } from '$lib/components/app'
    import { Button } from '$lib/components/ui/button/index.js'
    import type { PageProps } from './$types'

    let { data }: PageProps = $props()
</script>

<svelte:head>
    <title>Connect Omni for desktop</title>
</svelte:head>

<AuthShell
    title={`Connect Omni for desktop on ${data.request.deviceName}?`}
    description={`The app will be signed in as ${data.email}.`}>
    <p class="text-muted-foreground text-sm">
        Only allow this if you just started signing in from the desktop app. You can disconnect it
        at any time in Settings, under Desktop devices.
    </p>
    <form method="POST" class="space-y-3">
        <input type="hidden" name="redirect_uri" value={data.request.redirectUri} />
        <input type="hidden" name="code_challenge" value={data.request.codeChallenge} />
        <input type="hidden" name="state" value={data.request.state} />
        <input type="hidden" name="device_name" value={data.request.deviceName} />
        <input type="hidden" name="platform" value={data.request.platform} />
        <Button type="submit" formaction="?/allow" size="lg" class="w-full cursor-pointer">
            Allow
        </Button>
        <Button
            type="submit"
            formaction="?/cancel"
            variant="outline"
            size="lg"
            class="w-full cursor-pointer">
            Cancel
        </Button>
    </form>
</AuthShell>
