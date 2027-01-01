<script lang="ts">
    import { onDestroy, onMount } from 'svelte'
    import { goto } from '$app/navigation'
    import { resolve } from '$app/paths'
    import { z } from 'zod'
    import { toast } from 'svelte-sonner'
    import UserInput, { type ModelOption } from '$lib/components/user-input.svelte'
    import UploadChip from '$lib/components/upload-chip.svelte'
    import ApprovalModeMenu from '$lib/components/approval-mode-menu.svelte'
    import ChatFolderMenu from '$lib/components/chat-folder-menu.svelte'
    import ChatFolderMenuItems from '$lib/components/chat-folder-menu-items.svelte'
    import { chatFolders } from '$lib/desktop/chat-folder.svelte'
    import {
        fetchAppFolders,
        folderBridge,
        projectDefaultRootId,
        setProjectDefaultRootId,
        type ChatFolder,
    } from '$lib/desktop/folders'
    import { resolvePreferredModelId, setPreferredModelId, userPreferences } from '$lib/preferences'
    import { imageSupportFor, newChatModelFields } from '$lib/model-selection'
    import {
        isModelImage,
        pickerImageHint,
        previewUrlFor,
        revokePreview,
        withoutUnreadableImages,
    } from '$lib/attachments/images'
    import type { MentionedDocument } from '$lib/types/message'

    let {
        projectId,
        models,
        autoAvailable,
        skipApprovalsEnabled,
        disabled = false,
    }: {
        projectId: string
        models: ModelOption[]
        autoAvailable: boolean
        skipApprovalsEnabled: boolean
        disabled?: boolean
    } = $props()

    const chatResponse = z.object({ chatId: z.string().min(1) })
    const uploadResponse = z.object({
        id: z.string().min(1),
        filename: z.string().min(1),
        content_type: z.string(),
    })
    const messageResponse = z.object({ messageId: z.string().min(1) })
    type PendingUpload = {
        id: string
        filename: string
        contentType: string
        uploading: boolean
        previewUrl?: string
    }

    let value = $state('')
    let mentionedDocs = $state<MentionedDocument[]>([])
    let uploads = $state<PendingUpload[]>([])
    let uploadInput = $state<HTMLInputElement>()
    let pendingFolder = $state<ChatFolder | null>(null)
    // Only the desktop app shares folders. Known after hydration, so the server render matches.
    let canUseFolders = $state(false)
    onMount(() => {
        canUseFolders = folderBridge() !== undefined
    })
    let submitting = $state(false)
    let createdChatId = $state<string | null>(null)
    let messageSent = $state(false)
    let selectedModelId = $state<string | null>(resolvePreferredModelId(models, autoAvailable))
    const imageSupport = $derived(imageSupportFor(models, selectedModelId))
    onDestroy(() => uploads.forEach(revokePreview))
    const canSubmit = $derived(
        !disabled &&
            !submitting &&
            !uploads.some((u) => u.uploading) &&
            (value.trim().length > 0 || mentionedDocs.length > 0 || uploads.length > 0),
    )

    $effect(() => {
        const defaultRootId = canUseFolders ? projectDefaultRootId(projectId) : null
        if (defaultRootId === null) return
        fetchAppFolders()
            .then((folders) => {
                pendingFolder ??= folders?.find((f) => f.rootId === defaultRootId) ?? null
            })
            .catch((error) => console.error('Failed to load the default folder', error))
    })

    function chooseFolder(folder: ChatFolder | null) {
        pendingFolder = folder
        setProjectDefaultRootId(projectId, folder?.rootId ?? null)
    }

    async function attachFiles(files: FileList | File[] | null) {
        if (!files || disabled || submitting || messageSent) return
        const accepted = withoutUnreadableImages(
            files,
            imageSupport,
            pickerImageHint(models, selectedModelId),
        )
        for (const file of accepted) {
            const placeholderId = crypto.randomUUID()
            const previewUrl = previewUrlFor(file)
            uploads.push({
                id: placeholderId,
                filename: file.name,
                contentType: file.type,
                uploading: true,
                previewUrl,
            })
            try {
                const body = new FormData()
                body.append('file', file)
                const response = await fetch('/api/uploads', { method: 'POST', body })
                if (!response.ok) throw new Error('Upload failed')
                const uploaded = uploadResponse.parse(await response.json())
                uploads = uploads.map((u) =>
                    u.id === placeholderId
                        ? {
                              id: uploaded.id,
                              filename: uploaded.filename,
                              contentType: uploaded.content_type,
                              uploading: false,
                              previewUrl,
                          }
                        : u,
                )
            } catch {
                revokePreview({ previewUrl })
                uploads = uploads.filter((u) => u.id !== placeholderId)
                toast.error(`Failed to upload ${file.name}`)
            }
        }
        if (uploadInput) uploadInput.value = ''
    }

    async function submit() {
        if (!canSubmit) return
        if (imageSupport === false && uploads.some((u) => isModelImage(u.contentType))) {
            toast.error("Can't send images to this model", {
                description: pickerImageHint(models, selectedModelId),
            })
            return
        }
        submitting = true
        try {
            // Reuse the chat if sending its first message failed, rather than creating duplicates.
            if (!createdChatId) {
                const response = await fetch('/api/chat', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        projectId,
                        approvalMode: userPreferences.get('approvalMode'),
                        ...newChatModelFields(selectedModelId),
                    }),
                })
                if (!response.ok) throw new Error('Failed to create chat. Please try again.')
                createdChatId = chatResponse.parse(await response.json()).chatId
                if (pendingFolder) chatFolders.setFolder(createdChatId, pendingFolder)
            }
            if (!messageSent) {
                const response = await fetch(`/api/chat/${createdChatId}/messages`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        content: value.trim(),
                        attachmentIds: uploads.map((u) => u.id),
                        mentionedDocuments: mentionedDocs,
                    }),
                })
                if (!response.ok)
                    throw new Error(
                        'Failed to send message. Your draft is saved here; please try again.',
                    )
                messageResponse.parse(await response.json())
                messageSent = true
            }
            await goto(resolve(`/chat/${createdChatId}`), {
                invalidateAll: true,
                state: { stream: true },
            })
        } catch (error) {
            toast.error(error instanceof Error ? error.message : 'Failed to start chat')
        } finally {
            submitting = false
        }
    }
</script>

<input
    bind:this={uploadInput}
    type="file"
    multiple
    class="hidden"
    aria-label="Attach files"
    onchange={(event) => attachFiles(event.currentTarget.files)} />

{#snippet attachments()}
    {#if uploads.length > 0}
        <div class="flex flex-wrap items-center gap-2">
            {#each uploads as upload (upload.id)}
                <UploadChip
                    filename={upload.filename}
                    uploading={upload.uploading}
                    previewUrl={upload.previewUrl}
                    onRemove={() => {
                        if (submitting || messageSent) return
                        revokePreview(upload)
                        uploads = uploads.filter((u) => u.id !== upload.id)
                    }} />
            {/each}
        </div>
    {/if}
{/snippet}

<div inert={disabled || submitting || messageSent} class:opacity-60={disabled}>
    <UserInput
        bind:value
        bind:mentionedDocs
        inputMode="chat"
        onSubmit={submit}
        onInput={(input) => (value = input)}
        onAttachClick={() => uploadInput?.click()}
        addMenuItems={canUseFolders ? folderMenuItems : undefined}
        onFilesDropped={attachFiles}
        {attachments}
        {toolbar}
        {models}
        {autoAvailable}
        {selectedModelId}
        {canSubmit}
        disabled={disabled || submitting || messageSent}
        isLoading={submitting}
        placeholders={{ chat: 'Ask anything about this project...', search: 'Search...' }}
        maxWidth="max-w-none"
        onModelChange={(id) => {
            selectedModelId = id
            setPreferredModelId(id)
        }} />
    {#snippet folderMenuItems({ close }: { close: () => void })}
        <ChatFolderMenuItems folder={pendingFolder} onChoose={chooseFolder} {close} />
    {/snippet}
    {#snippet toolbar()}
        <ApprovalModeMenu
            mode={userPreferences.get('approvalMode')}
            autoAllowed={skipApprovalsEnabled}
            hasLocalFolder={pendingFolder !== null}
            onChange={(mode) => userPreferences.set('approvalMode', mode)} />
    {/snippet}
    {#if canUseFolders && pendingFolder}
        <div class="mt-1 flex">
            <ChatFolderMenu
                class="min-w-0"
                folder={pendingFolder}
                emptyLabel="Work in a folder"
                onChoose={chooseFolder} />
        </div>
    {/if}
</div>
{#if messageSent && !submitting && createdChatId}
    <a href={resolve(`/chat/${createdChatId}`)} class="mt-2 inline-block text-sm underline"
        >Open your chat</a>
{/if}
