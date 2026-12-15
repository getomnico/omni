<script lang="ts">
    import { goto } from '$app/navigation'
    import { resolve } from '$app/paths'
    import { toast } from 'svelte-sonner'
    import { PageContainer, PageHeader } from '$lib/components/app'
    import SkillForm, { type SkillFormValues } from '$lib/components/skills/skill-form.svelte'
    import type { PageData } from './$types.js'

    let { data }: { data: PageData } = $props()

    async function create(values: SkillFormValues) {
        const response = await fetch('/api/skills', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                name: values.name,
                description: values.description,
                instructions: values.instructions,
                visibility: values.isPublic ? 'public' : 'private',
            }),
        })
        if (!response.ok) {
            const body = await response.json()
            throw new Error(body.error ?? 'The server refused the request.')
        }
        toast.success('Skill created')
        await goto(resolve('/skills'), { invalidateAll: true })
    }
</script>

<svelte:head><title>New skill · Omni</title></svelte:head>

<PageContainer width="narrow">
    <PageHeader title="New skill" backHref={resolve('/skills')} backLabel="Skills" />
    <SkillForm
        initial={{ name: '', description: '', instructions: '', isPublic: false }}
        submitLabel="Create skill"
        canShare={data.user.role === 'admin'}
        cancelHref={resolve('/skills')}
        onSubmit={create} />
</PageContainer>
