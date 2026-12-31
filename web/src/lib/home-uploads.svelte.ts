export type PendingUpload = {
    id: string
    filename: string
    contentType: string
    sizeBytes: number
    uploading: boolean
    previewUrl?: string
}

// Module scope so attachments survive a search submit (which leaves Home) and
// reappear when the user comes back and switches to chat.
export const homeUploads = $state<{ items: PendingUpload[] }>({ items: [] })
