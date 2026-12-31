<script lang="ts">
    import { responseErrorMessage } from '$lib/utils/response-error'
    import { goto } from '$app/navigation'
    import { resolve } from '$app/paths'
    import { toast } from 'svelte-sonner'
    import { PageContainer, PageHeader } from '$lib/components/app'
    import SkillForm, { type SkillFormValues } from '$lib/components/skills/skill-form.svelte'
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
            throw new Error(await responseErrorMessage(response, "Couldn't create the skill."))
        }
        toast.success('Skill created')
        await goto(resolve('/skills'), { invalidateAll: true })
    }
</script>

<svelte:head><title>New skill - Omni</title></svelte:head>

<PageContainer width="narrow">
    <PageHeader title="New skill" backHref={resolve('/skills')} backLabel="Skills" />
    <SkillForm
        initial={{ name: '', description: '', instructions: '', isPublic: false }}
        submitLabel="Create skill"
        cancelHref={resolve('/skills')}
        onSubmit={create} />
</PageContainer>
