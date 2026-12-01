#!/usr/bin/env python3
"""Testy regresji ksalol-samy z terminala: .venv/bin/python selftest.py (potrzebny OPENROUTER_API_KEY)."""
import asyncio

import aiohttp

import bot


async def main() -> None:
    bot.bot.session = aiohttp.ClientSession()
    try:
        print(await bot._selftest())
    finally:
        await bot.bot.session.close()


if __name__ == '__main__':
    asyncio.run(main())
