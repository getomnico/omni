import { deserialize } from '$app/forms'
import { invalidateAll } from '$app/navigation'

export type FormActionOutcome = { ok: true; message: string | null } | { ok: false; error: string }

type SuccessData = { message?: string }

type FailureData = { error?: string; deleteError?: string }

/**
 * Posts to a named SvelteKit form action of the current page without a <form>.
 * Reloads page data on success so the UI reflects the change.
 */
export async function postFormAction(
    action: string,
    fields: Record<string, string> = {},
): Promise<FormActionOutcome> {
    try {
        const formData = new FormData()
        for (const [name, value] of Object.entries(fields)) formData.set(name, value)
        const response = await fetch(`?/${action}`, {
            method: 'POST',
            body: formData,
            headers: { 'x-sveltekit-action': 'true' },
        })
        const result = deserialize<SuccessData, FailureData>(await response.text())
        if (result.type === 'success') {
            await invalidateAll()
            return { ok: true, message: result.data?.message ?? null }
        }
        if (result.type === 'failure') {
            const error = result.data?.error ?? result.data?.deleteError
            if (error) return { ok: false, error }
        }
    } catch {
        return { ok: false, error: "Couldn't reach the server. Try again." }
    }
    return { ok: false, error: "That didn't work. Try again." }
}
