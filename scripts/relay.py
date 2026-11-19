#!/usr/bin/env python3
"""Forward the local Bridge API to the NAS over certificate-verified TLS."""

import argparse
import asyncio
import logging
import ssl
from pathlib import Path


async def copy_stream(reader, writer):
    while data := await asyncio.wait_for(reader.read(65536), timeout=120):
        writer.write(data)
        await asyncio.wait_for(writer.drain(), timeout=15)


async def relay(client_reader, client_writer, tls, host, port):
    upstream_writer = None
    tasks = set()
    try:
        async with asyncio.timeout(6):
            upstream_reader, upstream_writer = await asyncio.open_connection(host, port, ssl=tls)
        tasks = {
            asyncio.create_task(copy_stream(client_reader, upstream_writer)),
            asyncio.create_task(copy_stream(upstream_reader, client_writer)),
        }
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            task.result()
    except TimeoutError:
        # Idle HTTP connections are expendable. Aion opens another as needed.
        if upstream_writer is None:
            logging.warning("Connection to NAS timed out")
    except (OSError, ssl.SSLError) as error:
        logging.warning("NAS relay connection closed: %s", error)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        client_writer.close()
        if upstream_writer is not None:
            upstream_writer.close()


async def serve(port, nas_host, nas_port, certificate):
    tls = ssl.create_default_context(cafile=certificate)
    tls.minimum_version = ssl.TLSVersion.TLSv1_2
    server = await asyncio.start_server(
        lambda reader, writer: relay(reader, writer, tls, nas_host, nas_port),
        "127.0.0.1",
        port,
    )
    logging.info("Dots Bridge relay listening on 127.0.0.1:%s", port)
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("port", type=int)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    parser.add_argument("nas_host")
    parser.add_argument("nas_port", type=int)
    parser.add_argument("certificate", type=Path)
    args = parser.parse_args()
    asyncio.run(serve(args.port, args.nas_host, args.nas_port, args.certificate))
