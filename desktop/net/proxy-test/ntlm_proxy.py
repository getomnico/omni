"""A CONNECT proxy that requires real NTLMv2 sign-in, checked against a user file.

Squid's NTLM helpers either need a Windows domain or skip the cryptography, so this stands in for
a Windows-domain proxy. Users come from NTLM_USER_FILE (DOMAIN:user:password lines).
"""

import asyncio
import base64

import spnego


async def read_head(reader):
    data = await reader.readuntil(b"\r\n\r\n")
    lines = data.decode("latin-1").split("\r\n")
    method, target, _ = lines[0].split(" ", 2)
    headers = {}
    for line in lines[1:]:
        if ":" in line:
            name, value = line.split(":", 1)
            headers[name.strip().lower()] = value.strip()
    return method, target, headers


def deny(writer, challenge, close=False):
    header = f"Proxy-Authenticate: {challenge}\r\n"
    writer.write(
        b"HTTP/1.1 407 Proxy Authentication Required\r\n"
        + header.encode()
        + b"Content-Length: 0\r\n"
        + (b"Connection: close\r\n" if close else b"Connection: keep-alive\r\n")
        + b"\r\n"
    )


async def pipe(reader, writer):
    try:
        while data := await reader.read(65536):
            writer.write(data)
            await writer.drain()
    finally:
        writer.close()


async def handle(reader, writer):
    context = None
    try:
        while True:
            method, target, headers = await read_head(reader)
            auth = headers.get("proxy-authorization", "")
            if not auth.startswith("NTLM "):
                context = None
                deny(writer, "NTLM")
                await writer.drain()
                continue
            token = base64.b64decode(auth[5:])
            if context is None:
                context = spnego.server(protocol="ntlm")
            try:
                out = context.step(token)
            except Exception as err:
                print(f"NTLM rejected: {err}", flush=True)
                deny(writer, "NTLM", close=True)
                await writer.drain()
                return
            if not context.complete:
                deny(writer, "NTLM " + base64.b64encode(out).decode())
                await writer.drain()
                continue
            print(
                f"NTLM ok for {context.client_principal}, CONNECT {target}", flush=True
            )
            host, port = target.rsplit(":", 1)
            up_reader, up_writer = await asyncio.open_connection(host, int(port))
            writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            await writer.drain()
            await asyncio.gather(pipe(reader, up_writer), pipe(up_reader, writer))
            return
    except (asyncio.IncompleteReadError, ConnectionError):
        pass
    finally:
        writer.close()


async def main():
    server = await asyncio.start_server(handle, "0.0.0.0", 3128)
    async with server:
        await server.serve_forever()


asyncio.run(main())
