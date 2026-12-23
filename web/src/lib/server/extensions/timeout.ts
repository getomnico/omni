class ExtensionTimeout extends Error {
    constructor(what: string, timeoutMs: number) {
        super(`${what} took longer than ${timeoutMs}ms`)
    }
}

/** Rejects if `promise` hasn't settled within `timeoutMs`. `what` names the call in the error. */
export async function withTimeout<T>(
    promise: Promise<T>,
    timeoutMs: number,
    what: string,
): Promise<T> {
    let timer: ReturnType<typeof setTimeout> | undefined
    const timeout = new Promise<never>((_, reject) => {
        timer = setTimeout(() => reject(new ExtensionTimeout(what, timeoutMs)), timeoutMs)
    })
    try {
        return await Promise.race([promise, timeout])
    } finally {
        clearTimeout(timer)
    }
}
