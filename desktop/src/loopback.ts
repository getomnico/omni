import { createServer } from 'node:http';
import type { AddressInfo } from 'node:net';

const PAGE = (title: string, body: string) =>
    `<!doctype html><html lang="en"><head><meta charset="utf-8"><title>${title}</title>` +
    `<style>body{font-family:system-ui,sans-serif;display:flex;align-items:center;justify-content:center;height:100vh;margin:0;color:#1c1d21;background:#fbfaf7}` +
    `main{max-width:420px;text-align:center}h1{font-size:22px;font-weight:600}p{color:#5f6168}</style></head>` +
    `<body><main><h1>${title}</h1><p>${body}</p></main></body></html>`;

export const CALLBACK_PATH = '/callback';

export interface LoopbackListener<T> {
    redirectUri: string;
    /** Resolves with the first accepted result, or null on timeout or close. */
    result: Promise<T | null>;
    close(): void;
}

/**
 * Listens on 127.0.0.1 on a random port for the browser's redirect back. accept returns null for a
 * request that isn't ours (wrong state), which gets an error page while the listener keeps waiting.
 */
export async function startLoopbackListener<T>(
    accept: (params: URLSearchParams) => T | null,
    timeoutMs: number,
): Promise<LoopbackListener<T>> {
    let finish: (value: T | null) => void = () => {};
    const result = new Promise<T | null>((resolve) => (finish = resolve));

    let finished = false;
    const server = createServer((req, res) => {
        // One request per connection, so nothing is answered on a kept-alive socket after the listener is done.
        res.setHeader('connection', 'close');
        if (finished) {
            res.writeHead(404).end();
            return;
        }
        const url = new URL(req.url ?? '/', 'http://127.0.0.1');
        if (req.method !== 'GET' || url.pathname !== CALLBACK_PATH) {
            res.writeHead(404).end();
            return;
        }
        const accepted = accept(url.searchParams);
        res.setHeader('content-type', 'text/html; charset=utf-8');
        res.setHeader('cache-control', 'no-store');
        if (accepted === null) {
            res.writeHead(400).end(
                PAGE("This sign-in doesn't match", 'Go back to Omni and start the sign-in again.'),
            );
            return;
        }
        res.writeHead(200).end(PAGE('You can go back to Omni', 'You can close this tab.'));
        done(accepted);
    });

    const timer = setTimeout(() => done(null), timeoutMs);
    const done = (value: T | null) => {
        if (finished) return;
        finished = true;
        clearTimeout(timer);
        server.close();
        server.closeIdleConnections();
        finish(value);
    };

    await new Promise<void>((resolve, reject) => {
        server.once('error', reject);
        server.listen(0, '127.0.0.1', () => resolve());
    });
    const { port } = server.address() as AddressInfo;
    return {
        redirectUri: `http://127.0.0.1:${port}${CALLBACK_PATH}`,
        result,
        close: () => done(null),
    };
}
