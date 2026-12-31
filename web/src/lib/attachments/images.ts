// Image attachments in the chat composer.
//
// The AI service decides which models accept image input (see
// services/ai/vision_capability.py) and reports it as `supportsVision` on
// GET /models. The composer uses that to refuse images the chat's model can't
// read, so they are never silently turned into a "cannot be shown" note.

import { toast } from 'svelte-sonner'
import { AUTO_MODEL_ID, type ImageSupport, type PickerModel } from '$lib/model-selection'

// What the model receives as an image (matches IMAGE_MEDIA_TYPES in
// services/ai/attachments.py). Other image types are handled like any file.
const MODEL_IMAGE_TYPES = new Set(['image/png', 'image/jpeg', 'image/gif', 'image/webp'])

export function isModelImage(contentType: string | null | undefined): boolean {
    return !!contentType && MODEL_IMAGE_TYPES.has(contentType.toLowerCase())
}

/** The hint shown when a picked model can't read images. */
export function pickerImageHint(models: PickerModel[], selectedModelId: string | null): string {
    if (selectedModelId === AUTO_MODEL_ID) {
        return 'None of the models Auto can pick read images.'
    }
    const name = models.find((m) => m.id === selectedModelId)?.displayName ?? 'This model'
    return `${name} can't read images. Pick Auto or another model to attach them.`
}

export function chatImageHint(modelName: string | null): string {
    return `${modelName ?? 'This chat’s model'} can't read images. Start a new chat with another model to attach them.`
}

/**
 * Removes images the chat's model can't read and tells the user why. Returns
 * the files that can still be attached. Unknown support (null) lets images
 * through; the AI service still checks before sending them to the model.
 */
export function withoutUnreadableImages(
    files: FileList | File[],
    support: ImageSupport,
    hint: string,
): File[] {
    const all = Array.from(files)
    if (support !== false) return all
    const kept = all.filter((f) => !isModelImage(f.type))
    if (kept.length < all.length) {
        toast.error(all.length - kept.length === 1 ? 'Image not attached' : 'Images not attached', {
            description: hint,
        })
    }
    return kept
}

/** A local preview for an image file, or undefined for anything else. */
export function previewUrlFor(file: File): string | undefined {
    return isModelImage(file.type) ? URL.createObjectURL(file) : undefined
}

export function revokePreview(upload: { previewUrl?: string }) {
    if (upload.previewUrl) URL.revokeObjectURL(upload.previewUrl)
}
