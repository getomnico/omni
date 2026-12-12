import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { request } from 'node:http';
import { authorizeUrl, createPkce, parseIssuer, readCallback } from '../src/sign-in.ts';
import { startLoopbackListener } from '../src/loopback.ts';
import { cloudConfig } from '../src/cloud.ts';

const BASE = 'cloud.getomni.co';

test('PKCE challenge is the S256 of the verifier', () => {
    const { verifier, challenge } = createPkce();
    assert.match(verifier, /^[A-Za-z0-9_-]{43}$/);
    assert.equal(challenge, createHash('sha256').update(verifier).digest('base64url'));
    assert.match(challenge, /^[A-Za-z0-9_-]{43}$/);
});

test('authorize URL carries every field', () => {
    const url = new URL(
        authorizeUrl(new URL('https://app.cloud.getomni.co'), {
            redirectUri: 'http://127.0.0.1:5000/callback',
            challenge: 'c',
            state: 's',
            deviceName: "Pat's Mac",
            platform: 'macos',
        }),
    );
    assert.equal(url.origin + url.pathname, 'https://app.cloud.getomni.co/desktop');
    assert.equal(url.searchParams.get('redirect_uri'), 'http://127.0.0.1:5000/callback');
    assert.equal(url.searchParams.get('code_challenge_method'), 'S256');
    assert.equal(url.searchParams.get('device_name'), "Pat's Mac");
});

test('iss must be https://<slug>.<base domain>', () => {
    assert.deepEqual(parseIssuer('https://acme.cloud.getomni.co', BASE), {
        origin: 'https://acme.cloud.getomni.co',
        slug: 'acme',
    });
    for (const bad of [
        null,
        '',
        'http://acme.cloud.getomni.co',
        'https://acme.cloud.getomni.co:8443',
        'https://acme.cloud.getomni.co/path',
        'https://cloud.getomni.co',
        'https://a.b.cloud.getomni.co',
        'https://acme.cloud.getomni.co.evil.com',
        'https://evilcloud.getomni.co',
        'https://user@acme.cloud.getomni.co',
        'not a url',
    ]) {
        assert.equal(parseIssuer(bad, BASE), null, String(bad));
    }
});

test('a localhost base domain allows http and a port, for development', () => {
    assert.deepEqual(parseIssuer('http://acme.localhost:3000', 'localhost'), {
        origin: 'http://acme.localhost:3000',
        slug: 'acme',
    });
    assert.equal(parseIssuer('http://acme.localhost:3000', BASE), null);
});

test('callback with the wrong state is ignored', () => {
    const params = new URLSearchParams({
        state: 'other',
        code: 'x',
        iss: 'https://acme.cloud.getomni.co',
    });
    assert.equal(readCallback(params, 'mine', BASE), null);
});

test('callback results', () => {
    const ok = readCallback(
        new URLSearchParams({ state: 's', code: 'x', iss: 'https://acme.cloud.getomni.co' }),
        's',
        BASE,
    );
    assert.deepEqual(ok, {
        ok: true,
        code: 'x',
        workspace: { origin: 'https://acme.cloud.getomni.co', slug: 'acme' },
    });
    assert.deepEqual(
        readCallback(
            new URLSearchParams({
                state: 's',
                error: 'access_denied',
                iss: 'https://acme.cloud.getomni.co',
            }),
            's',
            BASE,
        ),
        {
            ok: false,
            error: 'Sign-in was cancelled.',
        },
    );
    assert.equal(
        readCallback(new URLSearchParams({ state: 's', code: 'x' }), 's', BASE)?.ok,
        false,
    );
    assert.equal(
        readCallback(
            new URLSearchParams({ state: 's', code: 'x', iss: 'https://evil.example' }),
            's',
            BASE,
        )?.ok,
        false,
    );
});

function get(url: string): Promise<number> {
    return new Promise((resolve, reject) => {
        request(url, (res) => {
            res.resume();
            resolve(res.statusCode ?? 0);
        })
            .on('error', reject)
            .end();
    });
}

test('listener keeps waiting through a wrong state and accepts the right one', async () => {
    const listener = await startLoopbackListener(
        (p) => (p.get('state') === 'good' ? p.get('code') : null),
        5000,
    );
    assert.match(listener.redirectUri, /^http:\/\/127\.0\.0\.1:\d+\/callback$/);
    assert.equal(await get(`${listener.redirectUri}?state=bad&code=1`), 400);
    assert.equal(await get(listener.redirectUri.replace('/callback', '/other')), 404);
    assert.equal(await get(`${listener.redirectUri}?state=good&code=2`), 200);
    assert.equal(await listener.result, '2');
    await assert.rejects(get(`${listener.redirectUri}?state=good&code=3`));
});

test('listener gives up after the timeout', async () => {
    const listener = await startLoopbackListener(() => 'x', 50);
    assert.equal(await listener.result, null);
});

test('cloud URL defaults and must be https', () => {
    assert.equal(cloudConfig({}).url.origin, 'https://app.cloud.getomni.co');
    assert.equal(cloudConfig({}).baseDomain, 'cloud.getomni.co');
    assert.equal(
        cloudConfig({ OMNI_CLOUD_URL: 'http://localhost:5173' }).url.origin,
        'http://localhost:5173',
    );
    assert.throws(() => cloudConfig({ OMNI_CLOUD_URL: 'http://cloud.example.com' }));
});
