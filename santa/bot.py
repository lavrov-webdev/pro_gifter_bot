import asyncio
import logging

from aiogram import Bot, Dispatcher, F, Router
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest, TelegramRetryAfter
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import SimpleEventIsolation
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from .store import GameError, Room, StaleCard, Store, label

LOG = logging.getLogger(__name__)
STATUS = {'open': 'идёт набор', 'drawing': 'жеребьёвка', 'done': 'завершена'}
PAGE_SIZE = 8


class Form(StatesGroup):
    title = State()
    budget = State()
    role = State()
    name = State()
    code = State()


def keyboard(*rows):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=text, callback_data=data) for text, data in row]
        for row in rows
    ])


def menu():
    return keyboard([('Создать комнату', 'create')], [('Присоединиться', 'join')],
                    [('Мои комнаты', 'mine:0')])


def page_bounds(page, count):
    page = min(max(0, page), max(0, (count - 1) // PAGE_SIZE))
    return page, slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE)


def navigation(prefix, page, count):
    arrows = []
    if page:
        arrows.append(('← Назад', f'{prefix}:{page - 1}'))
    if (page + 1) * PAGE_SIZE < count:
        arrows.append(('Ещё →', f'{prefix}:{page + 1}'))
    return [arrows] if arrows else []


def require_access(room: Room, uid):
    if room.owner != uid and uid not in room.members:
        raise GameError('Сначала вступите в комнату по приглашению.')


async def invitation(message, room, username):
    budget = f'\nБюджет подарка: {room.budget} ₽' if room.budget else ''
    await message.answer(f'🎄 Тайный Санта · {room.title}{budget}\n\n'
                         f'Вступить: https://t.me/{username}?start={room.code}\n'
                         f'Код комнаты: {room.code}')


async def clean_keyboards(bot, store, code, uid, current=None):
    ids = set(store.keyboards(code, uid))
    if current is not None:
        ids.add(current)
    for mid in ids:
        try:
            try:
                await bot.delete_message(uid, mid)
            except TelegramBadRequest as exc:
                if 'message to delete not found' not in exc.message.lower():
                    try:
                        await bot.edit_message_text('Выбор завершён 🎁', chat_id=uid, message_id=mid,
                                                    reply_markup=None)
                    except TelegramBadRequest as edit_error:
                        if 'message is not modified' not in edit_error.message.lower():
                            raise
        except TelegramAPIError:
            LOG.warning('Telegram could not clean up a draw message')
        else:
            store.forget_keyboard(code, uid, mid)


async def show_room(message, store, code, uid):
    room = store.room(code, uid)
    require_access(room, uid)
    rows = []
    lines = [f'🎄 {room.title}', f'Статус: {STATUS[room.status]}',
             f'Участников: {len(room.members)}']
    if room.budget:
        lines.append(f'Бюджет: {room.budget} ₽')
    if room.owner == uid:
        rows.append([('Состав комнаты', f'people:{code}:0')])
        if room.status == 'open':
            rows.extend([[('Приглашение', f'invite:{code}')], [('Начать жеребьёвку', f'start:{code}')]])
        else:
            lines.append(f'Выбрали: {room.drawn} из {len(room.members)}')
    if room.recipient:
        await clean_keyboards(message.bot, store, code, uid)
        lines.append(f'🎁 Вы дарите подарок: {room.recipient}')
    elif uid in room.members and room.status == 'drawing':
        rows.append([('Выбрать подарок', f'cards:{code}:0')])
    rows.append([('Мои комнаты', 'mine:0')])
    await message.answer('\n'.join(lines), reply_markup=keyboard(*rows))


async def ask_name(message, state, user):
    await state.set_state(Form.name)
    await state.update_data(profile_name=user.full_name)
    await message.answer(f'Как вас узнают в комнате? Предлагаю имя «{user.full_name}». '
                         'Подтвердите его кнопкой или отправьте другое имя.',
                         reply_markup=keyboard([('Подтвердить имя', 'name')]))


async def enter(message, state, store, user, code):
    room = store.room(code, user.id)
    if room.owner == user.id or user.id in room.members:
        await state.clear()
        await show_room(message, store, code, user.id)
        return
    if room.status != 'open':
        raise GameError('Набор уже закрыт.')
    await state.set_data({'code': code})
    await message.answer(f'Вы вступаете в комнату «{room.title}».')
    await ask_name(message, state, user)


async def finish_form(message, state, store, uid, name, username):
    data = await state.get_data()
    if 'code' in data:
        code = data['code']
        store.join(code, uid, name)
        await state.clear()
    else:
        code = store.create(uid, data['title'], data['budget'], name)
        await state.clear()
        await message.answer('Комната создана. Перешлите следующее сообщение в общий чат.')
        await invitation(message, store.room(code, uid), username)
    await show_room(message, store, code, uid)


async def show_cards(message, store, code, uid, page, edit=False, notice=None):
    tokens = store.cards(code, uid)
    page, window = page_bounds(page, len(tokens))
    buttons = [(f'🎁 {i}', f'pick:{code}:{token}')
               for i, token in enumerate(tokens[window], start=window.start + 1)]
    rows = [buttons[i:i + 2] for i in range(0, len(buttons), 2)]
    rows += navigation(f'page:{code}', page, len(tokens))
    text = (notice + '\n\n' if notice else '') + 'Выберите закрытую карточку. Кому вы дарите подарок?'
    markup = keyboard(*rows)
    if edit:
        try:
            await message.edit_text(text, reply_markup=markup)
        except TelegramBadRequest as exc:
            if 'message is not modified' not in exc.message.lower():
                raise
        mid = message.message_id
    else:
        sent = await message.answer(text, reply_markup=markup)
        mid = sent.message_id
    store.remember_keyboard(code, uid, mid)


async def notify_players(bot, code, title, players):
    for uid in players:
        for attempt in range(2):
            try:
                await bot.send_message(uid, f'В комнате «{title}» началась жеребьёвка!',
                                       reply_markup=keyboard([('Выбрать подарок', f'cards:{code}:0')]))
                break
            except TelegramRetryAfter as exc:
                if attempt == 0:
                    await asyncio.sleep(exc.retry_after)
            except TelegramAPIError:
                LOG.warning('Start notification could not be delivered')
                break


def dispatcher(store: Store, username: str):
    dp = Dispatcher(events_isolation=SimpleEventIsolation())
    router = Router()
    router.message.filter(F.chat.type == ChatType.PRIVATE)
    router.callback_query.filter(F.message.chat.type == ChatType.PRIVATE)

    @router.message(CommandStart())
    async def start(message: Message, state: FSMContext):
        await state.clear()
        parts = message.text.split(maxsplit=1)
        if len(parts) == 1:
            await message.answer('🎄 Тайный Санта', reply_markup=menu())
        else:
            try:
                await enter(message, state, store, message.from_user, parts[1].strip().upper())
            except GameError as exc:
                await message.answer(str(exc), reply_markup=menu())

    @router.message(Command('menu', 'cancel'))
    async def main_menu(message: Message, state: FSMContext):
        await state.clear()
        await message.answer('Главное меню', reply_markup=menu())

    @router.message(F.text)
    async def input_text(message: Message, state: FSMContext):
        step = await state.get_state()
        try:
            if step == Form.title:
                await state.update_data(title=label(message.text, 80))
                await state.set_state(Form.budget)
                await message.answer('Какой бюджет подарка в рублях?', reply_markup=keyboard([('Пропустить', 'skip')]))
            elif step == Form.budget:
                value = message.text.strip()
                if not value.isascii() or not value.isdecimal() or len(value) > 10 or not 1 <= int(value) <= 10**9:
                    raise GameError('Введите целое число от 1 до 1 000 000 000 или нажмите «Пропустить».')
                await ask_role(message, state, int(value))
            elif step == Form.name:
                await finish_form(message, state, store, message.from_user.id, message.text, username)
            elif step == Form.code:
                await enter(message, state, store, message.from_user, message.text.strip().upper())
            else:
                await message.answer('Выберите действие.', reply_markup=menu())
        except GameError as exc:
            await message.answer(str(exc))

    @router.callback_query(F.data)
    async def button(query: CallbackQuery, state: FSMContext):
        await query.answer()
        msg, user = query.message, query.from_user
        uid = user.id
        action, *args = query.data.split(':')
        try:
            if action == 'create':
                await state.clear()
                await state.set_state(Form.title)
                await msg.answer('Как назовём комнату?')
            elif action == 'join':
                await state.clear()
                await state.set_state(Form.code)
                await msg.answer('Введите код из приглашения.')
            elif action in ('skip', 'play', 'host', 'name'):
                step = await state.get_state()
                if action == 'skip' and step == Form.budget:
                    await ask_role(msg, state, None)
                elif action in ('play', 'host') and step == Form.role:
                    if action == 'play':
                        await ask_name(msg, state, user)
                    else:
                        await finish_form(msg, state, store, uid, None, username)
                elif action == 'name' and step == Form.name:
                    data = await state.get_data()
                    await finish_form(msg, state, store, uid, data['profile_name'], username)
                else:
                    raise GameError('Этот шаг уже завершён. Главное меню доступно по /menu.')
            elif action == 'mine':
                await state.clear()
                rooms = store.mine(uid)
                page, window = page_bounds(int(args[0]), len(rooms))
                rows = []
                for r in rooms[window]:
                    roles = []
                    if r['owner'] == uid:
                        roles.append('админ')
                    if r['playing']:
                        roles.append('участник')
                    rows.append([(f"{r['title']} · {', '.join(roles)} · {STATUS[r['status']]}", f"room:{r['code']}")])
                rows += navigation('mine', page, len(rooms))
                await msg.answer('Мои комнаты' if rooms else 'У вас пока нет комнат.',
                                 reply_markup=keyboard(*rows) if rows else menu())
            elif action in ('room', 'people', 'invite', 'start', 'cards', 'page', 'pick'):
                code = args[0]
                room = store.room(code, uid)
                require_access(room, uid)
                if action == 'room':
                    await show_room(msg, store, code, uid)
                elif action in ('people', 'invite', 'start'):
                    if room.owner != uid:
                        raise GameError('Это действие доступно организатору.')
                    if action == 'people':
                        page, window = page_bounds(int(args[1]), len(room.members))
                        names = list(room.members.values())[window]
                        rows = navigation(f'people:{code}', page, len(room.members))
                        rows.append([('К комнате', f'room:{code}')])
                        await msg.answer('\n'.join(names) or 'Пока никто не вступил.', reply_markup=keyboard(*rows))
                    elif action == 'invite':
                        if room.status != 'open':
                            raise GameError('Набор уже закрыт.')
                        await invitation(msg, room, username)
                    else:
                        players = store.start(code, uid)
                        await show_room(msg, store, code, uid)
                        await notify_players(msg.bot, code, room.title, players)
                elif action == 'pick':
                    try:
                        recipient = store.choose(code, uid, args[1])
                    except StaleCard as exc:
                        await show_cards(msg, store, code, uid, 0, edit=True, notice=str(exc))
                        return
                    await clean_keyboards(msg.bot, store, code, uid, msg.message_id)
                    await msg.answer(f'🎁 Вы дарите подарок: {recipient}', reply_markup=keyboard([('Мои комнаты', 'mine:0')]))
                elif room.recipient:
                    await show_room(msg, store, code, uid)
                else:
                    await show_cards(msg, store, code, uid, int(args[1]), edit=(action == 'page'))
        except GameError as exc:
            await msg.answer(str(exc))

    dp.include_router(router)
    return dp


async def ask_role(message, state, budget):
    await state.update_data(budget=budget)
    await state.set_state(Form.role)
    await message.answer('Вы тоже играете?', reply_markup=keyboard([('Я тоже играю', 'play')],
                                                                    [('Только организую', 'host')]))
