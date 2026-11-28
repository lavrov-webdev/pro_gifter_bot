import tempfile
import unittest
from pathlib import Path

from aiogram import Bot
from aiogram.client.session.base import BaseSession
from aiogram.exceptions import TelegramBadRequest, TelegramNetworkError
from aiogram.methods import AnswerCallbackQuery, DeleteMessage, EditMessageText, SendMessage
from aiogram.types import Message, Update

from santa.bot import dispatcher
from santa.store import Store


class Telegram(BaseSession):
    """In-memory Telegram transport. Updates still go through the real dispatcher."""
    def __init__(self):
        super().__init__()
        self.calls = []
        self.last = {}
        self.old = False
        self.fail_delivery = False
        self.serial = 0

    async def make_request(self, bot, method, timeout=None):
        self.calls.append(method)
        if isinstance(method, DeleteMessage) and self.old:
            raise TelegramBadRequest(method, "message can't be deleted")
        if isinstance(method, SendMessage):
            if self.fail_delivery and 'Вы дарите подарок' in method.text:
                raise TelegramNetworkError(method, 'simulated connection loss')
            self.serial += 1
            msg = Message.model_validate(dict(message_id=self.serial, date=100,
                                             chat={'id': method.chat_id, 'type': 'private'},
                                             text=method.text, reply_markup=method.reply_markup),
                                         context={'bot': bot})
            self.last[method.chat_id] = msg
            return msg
        if isinstance(method, (DeleteMessage, AnswerCallbackQuery, EditMessageText)):
            return True
        raise AssertionError(type(method))

    async def close(self):
        pass

    async def stream_content(self, *args, **kwargs):
        raise NotImplementedError
        yield


class BotTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = Store(Path(temp.name) / 'bot.sqlite')
        self.session = Telegram()
        self.bot = Bot('123456:test', session=self.session)
        self.dp = dispatcher(self.store, 'santa_demo_bot')
        self.seq = 0

    async def update(self, uid, *, text=None, data=None, message=None, chat_type='private'):
        self.seq += 1
        user = {'id': uid, 'is_bot': False, 'first_name': f'Игрок {uid}'}
        if data is None:
            event = {'message': {'message_id': self.seq, 'date': 100, 'from': user,
                                 'chat': {'id': uid, 'type': chat_type}, 'text': text}}
        else:
            origin = message or self.session.last[uid]
            event = {'callback_query': {'id': str(self.seq), 'from': user, 'chat_instance': '123',
                                        'message': origin.model_dump(by_alias=True, exclude_none=True),
                                        'data': data}}
        update = Update.model_validate({'update_id': self.seq, **event}, context={'bot': self.bot})
        await self.dp.feed_update(self.bot, update)

    async def create(self, plays):
        await self.update(1, text='/start')
        await self.update(1, data='create')
        await self.update(1, text='Санта')
        if plays:
            await self.update(1, text='500')
            await self.update(1, data='play')
            await self.update(1, data='name')
        else:
            await self.update(1, data='skip')
            await self.update(1, data='host')
        invite = next(c.text for c in self.session.calls if isinstance(c, SendMessage) and '?start=' in c.text)
        return invite.split('?start=')[1].split()[0]

    async def join(self, uid, code):
        await self.update(uid, text=f'/start {code}')
        await self.update(uid, data='name')

    async def draw(self, uid, code):
        await self.update(uid, data=f'cards:{code}:0')
        message = self.session.last[uid]
        data = message.reply_markup.inline_keyboard[0][0].callback_data
        await self.update(uid, data=data, message=message)
        return message.message_id

    async def test_playing_host_and_idempotent_reentry(self):
        code = await self.create(True)
        await self.join(2, code)
        await self.update(2, text=f'/start {code}')
        await self.update(1, data=f'start:{code}')
        await self.update(3, text=f'/start {code}')
        self.assertIn('закрыт', self.session.last[3].text)
        mid = await self.draw(2, code)
        self.assertTrue(any(isinstance(c, DeleteMessage) and c.message_id == mid for c in self.session.calls))
        self.assertIn('Игрок 1', self.session.last[2].text)
        await self.draw(1, code)
        self.assertEqual(self.store.room(code, 1).status, 'done')
        await self.update(2, data=f'room:{code}')
        self.assertIn('Вы дарите подарок: Игрок 1', self.session.last[2].text)

    async def test_nonplaying_host_and_old_keyboard(self):
        code = await self.create(False)
        await self.join(2, code)
        await self.update(3, text='/start')
        await self.update(3, data='join')
        await self.update(3, text=code.lower())
        await self.update(3, text='Третий')
        await self.update(1, data=f'start:{code}')
        self.session.old = True
        mid = await self.draw(2, code)
        self.assertTrue(any(isinstance(c, EditMessageText) and c.message_id == mid and c.reply_markup is None
                            for c in self.session.calls))
        await self.draw(3, code)
        await self.update(1, data=f'room:{code}')
        self.assertIn('Выбрали: 2 из 2', self.session.last[1].text)
        self.assertNotIn('Вы дарите', self.session.last[1].text)

    async def test_restart_after_saved_choice_before_delivery(self):
        code = await self.create(True)
        await self.join(2, code)
        await self.update(1, data=f'start:{code}')
        self.session.fail_delivery = True
        with self.assertRaises(TelegramNetworkError):
            await self.draw(1, code)
        self.session.fail_delivery = False
        self.dp = dispatcher(Store(self.store.path), 'santa_demo_bot')
        await self.update(1, text='/start')
        await self.update(1, data='mine:0')
        await self.update(1, data=f'room:{code}')
        self.assertIn('Вы дарите подарок: Игрок 2', self.session.last[1].text)

    async def test_group_message_ignored(self):
        await self.update(12, text='/start', chat_type='group')
        self.assertEqual(self.session.calls, [])
