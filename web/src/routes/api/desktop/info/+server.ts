import { json } from '@sveltejs/kit'
import { DESKTOP_API_VERSION } from '$lib/server/desktop'
import type { RequestHandler } from './$types'

/** Public, so the desktop app can check a server before signing in and on every launch. */
export const GET: RequestHandler = () => json({ desktopApi: DESKTOP_API_VERSION })
