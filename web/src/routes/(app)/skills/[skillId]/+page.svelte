<script lang="ts">
    import { responseErrorMessage } from '$lib/utils/response-error'
    import { goto, invalidateAll } from '$app/navigation'
    import { resolve } from '$app/paths'
    import { toast } from 'svelte-sonner'
    import { PageContainer, PageHeader } from '$lib/components/app'
    import SkillForm, { type SkillFormValues } from '$lib/components/skills/skill-form.svelte'
    import type { PageData } from './$types.js'

    let { data }: { data: PageData } = $props()

    async function save(values: SkillFormValues) {
        const response = await fetch(`/api/skills/${data.skill.id}`, {
            method: 'PUT',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                name: values.name,
                description: values.description,
                instructions: values.instructions,
                visibility: values.isPublic ? 'public' : 'private',
            }),
        })
        if (!response.ok) {
            throw new Error(await responseErrorMessage(response, "Couldn't save the skill."))
        }
        toast.success('Skill updated')
        await invalidateAll()
        await goto(resolve('/skills'))
    }
</script>

<svelte:head><title>{data.skill.name} - Omni</title></svelte:head>

<PageContainer width="narrow">
    <PageHeader title={data.skill.name} backHref={resolve('/skills')} backLabel="Skills" />
    {#key data.skill.id}
        <SkillForm
            initial={{
                name: data.skill.name,
                description: data.skill.description,
                instructions: data.skill.instructions,
                isPublic: data.skill.visibility === 'public',
            }}
            submitLabel="Save changes"
            cancelHref={resolve('/skills')}
            onSubmit={save} />
    {/key}
</PageContainer>
