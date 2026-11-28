import asyncio
import logging
import os
from pathlib import Path

from aiogram import Bot
from aiogram.methods import GetUpdates

from .bot import dispatcher
from .store import Store


async def main():
    heartbeat = Path('/tmp/santa-poll')
    heartbeat.unlink(missing_ok=True)
    store = Store(os.environ.get('DATABASE_PATH', 'data/santa.sqlite3'))
    async with Bot(token=os.environ['BOT_TOKEN']) as bot:
        me = await bot.get_me()

        @bot.session.middleware()
        async def polling_health(make_request, bot, method):
            result = await make_request(bot, method)
            if isinstance(method, GetUpdates):
                heartbeat.touch()
            return result

        await dispatcher(store, me.username).start_polling(bot, polling_timeout=10)


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO)
    asyncio.run(main())
