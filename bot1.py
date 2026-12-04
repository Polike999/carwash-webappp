import asyncio
import logging
import os
import aiosqlite
from datetime import datetime, timedelta
from aiogram import Bot, Dispatcher, Router, F
from aiogram.filters import Command
from aiogram.types import Message, CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from dotenv import load_dotenv

load_dotenv()

# ================== НАСТРОЙКИ ==================
BOT_TOKEN = os.getenv("BOT_TOKEN")
ADMIN_ID = int(os.getenv("ADMIN_ID"))
DB_NAME = os.getenv("DB_NAME", "carwash_bot.db")

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

router = Router()

# ================== БАЗА ДАННЫХ ==================
async def init_db():
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute('''
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                username TEXT,
                first_name TEXT,
                phone TEXT,
                created_at TEXT
            )
        ''')
        await db.execute('''
            CREATE TABLE IF NOT EXISTS car_washes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                city TEXT,
                name TEXT,
                address TEXT,
                phone TEXT,
                work_hours TEXT
            )
        ''')
        await db.execute('''
            CREATE TABLE IF NOT EXISTS services (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT,
                price INTEGER,
                duration_min INTEGER
            )
        ''')
        await db.execute('''
            CREATE TABLE IF NOT EXISTS bookings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER,
                car_wash_id INTEGER,
                service_id INTEGER,
                car_model TEXT,
                car_plate TEXT,
                booking_date TEXT,
                booking_time TEXT,
                status TEXT DEFAULT 'active',
                created_at TEXT,
                FOREIGN KEY(car_wash_id) REFERENCES car_washes(id),
                FOREIGN KEY(service_id) REFERENCES services(id)
            )
        ''')

        # Проверяем, нужно ли заполнить базу
        cursor = await db.execute("SELECT COUNT(*) FROM car_washes")
        count = (await cursor.fetchone())[0]
        if count == 0:
            washes = [
                ("Ставрополь", "АкваЛюкс", "ул. Мира, 15", "+7(8652)12-34-56", "09:00-21:00"),
                ("Ставрополь", "Чистый Авто", "пр. Карла Маркса, 82", "+7(8652)23-45-67", "08:00-22:00"),
                ("Ставрополь", "Мойка №1", "ул. Доваторцев, 34", "+7(8652)34-56-78", "09:00-21:00"),
                ("Ставрополь", "Спаркл", "ул. Ленина, 211", "+7(8652)45-67-89", "10:00-20:00"),
                ("Ставрополь", "Кристалл", "ул. Пушкина, 12", "+7(8652)56-78-90", "09:00-21:00"),
                ("Москва", "Москва Сити Мойка", "Ленинский проспект, 42", "+7(495)111-22-33", "08:00-23:00"),
                ("Москва", "Столица Clean", "Кутузовский проспект, 15", "+7(495)222-33-44", "09:00-22:00"),
                ("Москва", "Авто SPA", "ул. Тверская, 8", "+7(495)333-44-55", "10:00-21:00"),
                ("Москва", "Премиум Wash", "ул. Арбат, 23", "+7(495)444-55-66", "09:00-22:00"),
                ("Москва", "Турбо Мойка", "Каширское шоссе, 12", "+7(495)555-66-77", "08:00-23:00"),
            ]
            await db.executemany(
                "INSERT INTO car_washes (city, name, address, phone, work_hours) VALUES (?, ?, ?, ?, ?)",
                washes
            )

        cursor = await db.execute("SELECT COUNT(*) FROM services")
        count = (await cursor.fetchone())[0]
        if count == 0:
            services = [
                ("Стандарт (кузов + коврики)", 500, 30),
                ("Комплекс (кузов + салон)", 900, 60),
                ("Премиум (полная мойка + воск)", 1500, 90),
                ("Детейлинг (глубокая очистка)", 3000, 180),
            ]
            await db.executemany(
                "INSERT INTO services (name, price, duration_min) VALUES (?, ?, ?)",
                services
            )

        await db.commit()
        logger.info("База данных инициализирована")

async def save_user(user_id, username, first_name):
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute(
            "INSERT OR IGNORE INTO users (user_id, username, first_name, created_at) VALUES (?, ?, ?, ?)",
            (user_id, username, first_name, datetime.now().strftime("%Y-%m-%d %H:%M"))
        )
        await db.commit()

async def notify_admin(text: str, bot: Bot):
    """Отправить уведомление администратору"""
    try:
        await bot.send_message(ADMIN_ID, text, parse_mode="HTML")
    except Exception as e:
        logger.error(f"Не удалось уведомить админа: {e}")

# ================== СОСТОЯНИЯ (FSM) ==================
class BookingStates(StatesGroup):
    selecting_city = State()
    selecting_wash = State()
    selecting_service = State()
    entering_car = State()
    selecting_time = State()
    confirming = State()

class CancelStates(StatesGroup):
    selecting_booking = State()

class AdminStates(StatesGroup):
    adding_wash = State()
    broadcasting = State()
    waiting_message = State()

# ================== КЛАВИАТУРЫ ==================
def get_main_menu():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🚗 Забронировать мойку", callback_data="book")],
        [InlineKeyboardButton(text="📋 Мои брони", callback_data="my_bookings")],
        [InlineKeyboardButton(text="❌ Отменить бронь", callback_data="cancel_booking")],
        [InlineKeyboardButton(text="ℹ️ О нас", callback_data="about")],
    ])

def get_cities_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🏙 Ставрополь", callback_data="city_Ставрополь")],
        [InlineKeyboardButton(text="🏙 Москва", callback_data="city_Москва")],
        [InlineKeyboardButton(text="🔙 Назад", callback_data="back_to_menu")],
    ])

def get_admin_menu():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📊 Статистика", callback_data="admin_stats")],
        [InlineKeyboardButton(text="📋 Все брони", callback_data="admin_bookings")],
        [InlineKeyboardButton(text="👥 Пользователи", callback_data="admin_users")],
        [InlineKeyboardButton(text="📢 Рассылка", callback_data="admin_broadcast")],
        [InlineKeyboardButton(text="➕ Добавить мойку", callback_data="admin_add_wash")],
        [InlineKeyboardButton(text="🔙 В главное меню", callback_data="back_to_menu")],
    ])

# ================== ХЕНДЛЕРЫ ==================
@router.message(Command("start"))
async def cmd_start(message: Message, state: FSMContext):
    await state.clear()
    await save_user(message.from_user.id, message.from_user.username, message.from_user.first_name)
    await message.answer(
        f"Здравствуйте, {message.from_user.first_name}! 👋\n\n"
        f"Добро пожаловать в сеть автомоек <b>«Чистый Путь»</b>.\n\n"
        f"🏢 20 точек в Ставрополе и Москве\n"
        f"⏰ Работаем ежедневно с 8:00 до 23:00\n"
        f"⭐ Гарантия качества\n\n"
        f"Выберите действие:",
        reply_markup=get_main_menu(),
        parse_mode="HTML"
    )

@router.message(Command("cancel"))
async def cmd_cancel(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("Действие отменено.", reply_markup=get_main_menu())

@router.message(Command("admin"))
async def cmd_admin(message: Message, state: FSMContext):
    if message.from_user.id != ADMIN_ID:
        return await message.answer("⛔ Доступ запрещён!")
    await state.clear()
    await message.answer("🔧 <b>Панель администратора</b>", reply_markup=get_admin_menu(), parse_mode="HTML")

@router.callback_query(F.data == "back_to_menu")
async def back_to_menu(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.message.edit_text("Главное меню:", reply_markup=get_main_menu())
    await callback.answer()

@router.callback_query(F.data == "about")
async def about(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.message.edit_text(
        "ℹ️ <b>О компании «Чистый Путь»</b>\n\n"
        "🏢 Сеть автомоек с 2020 года\n"
        "📍 20 точек в Ставрополе и Москве\n"
        "👨‍🔧 Профессиональное оборудование\n"
        "🧴 Экологичные моющие средства\n"
        "⭐ Более 10 000 довольных клиентов\n\n"
        "📞 Горячая линия: 8-800-555-35-35\n"
        "🌐 Сайт: chistiy-put.ru",
        reply_markup=get_main_menu(),
        parse_mode="HTML"
    )
    await callback.answer()

# --- ПРОЦЕСС БРОНИРОВАНИЯ ---
@router.callback_query(F.data == "book")
async def process_book(callback: CallbackQuery, state: FSMContext):
    await state.set_state(BookingStates.selecting_city)
    await callback.message.edit_text("🏙 <b>Выберите город:</b>", reply_markup=get_cities_keyboard(), parse_mode="HTML")
    await callback.answer()

@router.callback_query(F.data.startswith("city_"), BookingStates.selecting_city)
async def process_city(callback: CallbackQuery, state: FSMContext):
    city = callback.data.split("_", 1)[1]
    await state.update_data(city=city)
    await state.set_state(BookingStates.selecting_wash)

    async with aiosqlite.connect(DB_NAME) as db:
        cursor = await db.execute("SELECT id, name, address FROM car_washes WHERE city=?", (city,))
        washes = await cursor.fetchall()

    buttons = []
    for w_id, name, address in washes:
        buttons.append([InlineKeyboardButton(text=f"📍 {name}", callback_data=f"wash_{w_id}")])
    buttons.append([InlineKeyboardButton(text="🔙 Назад", callback_data="book")])

    await callback.message.edit_text(
        f"🏙 <b>{city}</b> — выберите автомойку:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
        parse_mode="HTML"
    )
    await callback.answer()

@router.callback_query(F.data.startswith("wash_"), BookingStates.selecting_wash)
async def process_wash(callback: CallbackQuery, state: FSMContext):
    wash_id = int(callback.data.split("_", 1)[1])
    await state.update_data(wash_id=wash_id)
    await state.set_state(BookingStates.selecting_service)

    async with aiosqlite.connect(DB_NAME) as db:
        cursor = await db.execute("SELECT id, name, price, duration_min FROM services ORDER BY price")
        services = await cursor.fetchall()

    buttons = []
    for s_id, name, price, duration in services:
        buttons.append([InlineKeyboardButton(
            text=f"💰 {name} — {price}₽ ({duration} мин)",
            callback_data=f"service_{s_id}"
        )])
    buttons.append([InlineKeyboardButton(text="🔙 Назад", callback_data="book")])

    await callback.message.edit_text(
        "🧼 <b>Выберите услугу:</b>",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
        parse_mode="HTML"
    )
    await callback.answer()

@router.callback_query(F.data.startswith("service_"), BookingStates.selecting_service)
async def process_service(callback: CallbackQuery, state: FSMContext):
    service_id = int(callback.data.split("_", 1)[1])
    await state.update_data(service_id=service_id)
    await state.set_state(BookingStates.entering_car)

    await callback.message.edit_text(
        "🚗 <b>Укажите данные автомобиля:</b>\n\n"
        "Отправьте марку и гос. номер в формате:\n"
        "<i>Toyota Camry А123БВ777</i>",
        parse_mode="HTML"
    )
    await callback.answer()

@router.message(BookingStates.entering_car)
async def process_car(message: Message, state: FSMContext):
    text = message.text.strip()
    if len(text) < 5:
        return await message.answer("⚠️ Слишком коротко. Укажите марку и номер, например: <i>Toyota Camry А123БВ777</i>", parse_mode="HTML")

    await state.update_data(car_info=text)
    await state.set_state(BookingStates.selecting_time)

    data = await state.get_data()
    wash_id = data['wash_id']

    tomorrow = datetime.now() + timedelta(days=1)
    date_str = tomorrow.strftime("%d.%m.%Y")

    buttons = []
    row = []
    for hour in range(9, 21):
        time_str = f"{hour}:00"
        row.append(InlineKeyboardButton(text=time_str, callback_data=f"time_{date_str}_{time_str}"))
        if len(row) == 3:
            buttons.append(row)
            row = []
    if row:
        buttons.append(row)

    buttons.append([InlineKeyboardButton(text="🔙 Назад", callback_data="book")])

    await message.answer(
        f"⏰ <b>Выберите время на {date_str}:</b>",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
        parse_mode="HTML"
    )

@router.callback_query(F.data.startswith("time_"), BookingStates.selecting_time)
async def process_time(callback: CallbackQuery, state: FSMContext):
    parts = callback.data.split("_", 2)
    date_str = parts[1]
    time_str = parts[2]

    data = await state.get_data()
    wash_id = data['wash_id']
    service_id = data['service_id']
    user_id = callback.from_user.id
    car_info = data.get('car_info', 'Не указано')

    async with aiosqlite.connect(DB_NAME) as db:
        cursor = await db.execute(
            "SELECT id FROM bookings WHERE car_wash_id=? AND booking_date=? AND booking_time=? AND status='active'",
            (wash_id, date_str, time_str)
        )
        if await cursor.fetchone():
            await callback.answer("⚠️ Это время уже занято! Выберите другое.", show_alert=True)
            return

        cursor = await db.execute("SELECT name, address, city FROM car_washes WHERE id=?", (wash_id,))
        wash_info = await cursor.fetchone()

        cursor = await db.execute("SELECT name, price FROM services WHERE id=?", (service_id,))
        service_info = await cursor.fetchone()

        await db.execute(
            "INSERT INTO bookings (user_id, car_wash_id, service_id, car_model, booking_date, booking_time, status, created_at) VALUES (?, ?, ?, ?, ?, ?, 'active', ?)",
            (user_id, wash_id, service_id, car_info, date_str, time_str, datetime.now().strftime("%Y-%m-%d %H:%M"))
        )
        await db.commit()

    await state.clear()

    confirmation = (
        f"✅ <b>Бронь успешно создана!</b>\n\n"
        f"🏙 Город: {wash_info[2]}\n"
        f"🏢 Мойка: {wash_info[0]}\n"
        f"📍 Адрес: {wash_info[1]}\n"
        f"🧼 Услуга: {service_info[0]}\n"
        f"💰 Стоимость: {service_info[1]}₽\n"
        f"🚗 Авто: {car_info}\n"
        f"📅 Дата: {date_str}\n"
        f"⏰ Время: {time_str}\n\n"
        f"Ждём вас! Если планы изменились — отмените бронь в главном меню."
    )

    await callback.message.edit_text(confirmation, reply_markup=get_main_menu(), parse_mode="HTML")
    await callback.answer()

    # Уведомление админу
    await notify_admin(
        f"🔔 <b>Новая бронь!</b>\n\n"
        f"👤 Пользователь: {callback.from_user.first_name} (ID: {user_id})\n"
        f"🏢 Мойка: {wash_info[0]}\n"
        f"📅 {date_str} в {time_str}\n"
        f"🧼 {service_info[0]} — {service_info[1]}₽\n"
        f"🚗 {car_info}",
        callback.message.bot
    )

# --- МОИ БРОНИ ---
@router.callback_query(F.data == "my_bookings")
async def process_my_bookings(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    user_id = callback.from_user.id

    async with aiosqlite.connect(DB_NAME) as db:
        cursor = await db.execute('''
            SELECT b.id, c.city, c.name, c.address, s.name, s.price, b.booking_date, b.booking_time, b.car_model
            FROM bookings b
            JOIN car_washes c ON b.car_wash_id = c.id
            JOIN services s ON b.service_id = s.id
            WHERE b.user_id = ? AND b.status = 'active'
            ORDER BY b.booking_date, b.booking_time
        ''', (user_id,))
        bookings = await cursor.fetchall()

    if not bookings:
        await callback.message.edit_text("📋 У вас пока нет активных броней.", reply_markup=get_main_menu())
        await callback.answer()
        return

    text = "📋 <b>Ваши активные брони:</b>\n\n"
    for b_id, city, name, address, service, price, date, time, car in bookings:
        text += f"🆔 #{b_id} | {city}, {name}\n"
        text += f"📍 {address}\n"
        text += f"🧼 {service} — {price}₽\n"
        text += f"🚗 {car}\n"
        text += f"📅 {date} в {time}\n\n"

    await callback.message.edit_text(text, reply_markup=get_main_menu(), parse_mode="HTML")
    await callback.answer()

# --- ОТМЕНА БРОНИ ---
@router.callback_query(F.data == "cancel_booking")
async def process_cancel_menu(callback: CallbackQuery, state: FSMContext):
    await state.set_state(CancelStates.selecting_booking)
    user_id = callback.from_user.id

    async with aiosqlite.connect(DB_NAME) as db:
        cursor = await db.execute('''
            SELECT b.id, c.name, b.booking_date, b.booking_time
            FROM bookings b
            JOIN car_washes c ON b.car_wash_id = c.id
            WHERE b.user_id = ? AND b.status = 'active'
        ''', (user_id,))
        bookings = await cursor.fetchall()

    if not bookings:
        await state.clear()
        await callback.message.edit_text("У вас нет броней для отмены.", reply_markup=get_main_menu())
        await callback.answer()
        return

    buttons = []
    for b_id, name, date, time in bookings:
        buttons.append([InlineKeyboardButton(text=f"❌ {name} ({date} {time})", callback_data=f"cancel_{b_id}")])
    buttons.append([InlineKeyboardButton(text="🔙 Отмена", callback_data="back_to_menu")])

    await callback.message.edit_text("Выберите бронь для отмены:", reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))
    await callback.answer()

@router.callback_query(F.data.startswith("cancel_"), CancelStates.selecting_booking)
async def process_cancel_confirm(callback: CallbackQuery, state: FSMContext):
    booking_id = int(callback.data.split("_", 1)[1])
    user_id = callback.from_user.id

    async with aiosqlite.connect(DB_NAME) as db:
        cursor = await db.execute("SELECT id FROM bookings WHERE id=? AND user_id=?", (booking_id, user_id))
        if not await cursor.fetchone():
            await callback.answer("Ошибка доступа!", show_alert=True)
            return
        await db.execute("UPDATE bookings SET status='cancelled' WHERE id=?", (booking_id,))
        await db.commit()

    await state.clear()
    await callback.message.edit_text("✅ Бронь отменена. Ждём вас в другой раз!", reply_markup=get_main_menu())
    await callback.answer()

# ================== АДМИН-ПАНЕЛЬ ==================
@router.callback_query(F.data == "admin_stats")
async def admin_stats(callback: CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        return await callback.answer("⛔ Доступ запрещён!", show_alert=True)

    async with aiosqlite.connect(DB_NAME) as db:
        cursor = await db.execute("SELECT COUNT(*) FROM users")
        users = (await cursor.fetchone())[0]

        cursor = await db.execute("SELECT COUNT(*) FROM bookings WHERE status='active'")
        active = (await cursor.fetchone())[0]

        cursor = await db.execute("SELECT COUNT(*) FROM bookings")
        total = (await cursor.fetchone())[0]

        cursor = await db.execute("SELECT COUNT(*) FROM bookings WHERE status='cancelled'")
        cancelled = (await cursor.fetchone())[0]

        cursor = await db.execute("SELECT COALESCE(SUM(s.price), 0) FROM bookings b JOIN services s ON b.service_id = s.id WHERE b.status='active'")
        revenue = (await cursor.fetchone())[0]

    await callback.message.edit_text(
        f"📊 <b>Статистика:</b>\n\n"
        f"👥 Пользователей: {users}\n"
        f"📋 Всего броней: {total}\n"
        f"✅ Активных: {active}\n"
        f"❌ Отменено: {cancelled}\n"
        f"💰 Выручка (активные): {revenue}₽",
        reply_markup=get_admin_menu(),
        parse_mode="HTML"
    )
    await callback.answer()

@router.callback_query(F.data == "admin_bookings")
async def admin_bookings(callback: CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        return await callback.answer("⛔ Доступ запрещён!", show_alert=True)

    async with aiosqlite.connect(DB_NAME) as db:
        cursor = await db.execute('''
            SELECT b.id, u.first_name, c.name, b.booking_date, b.booking_time, s.name, b.status
            FROM bookings b
            JOIN users u ON b.user_id = u.user_id
            JOIN car_washes c ON b.car_wash_id = c.id
            JOIN services s ON b.service_id = s.id
            ORDER BY b.created_at DESC LIMIT 20
        ''')
        bookings = await cursor.fetchall()

    if not bookings:
        text = "📋 Броней пока нет."
    else:
        text = "📋 <b>Последние 20 броней:</b>\n\n"
        for b_id, name, wash, date, time, service, status in bookings:
            status_emoji = "✅" if status == "active" else "❌"
            text += f"{status_emoji} #{b_id} | {name}\n"
            text += f"   {wash} | {date} {time}\n"
            text += f"   {service}\n\n"

    await callback.message.edit_text(text, reply_markup=get_admin_menu(), parse_mode="HTML")
    await callback.answer()

@router.callback_query(F.data == "admin_users")
async def admin_users(callback: CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        return await callback.answer("⛔ Доступ запрещён!", show_alert=True)

    async with aiosqlite.connect(DB_NAME) as db:
        cursor = await db.execute("SELECT COUNT(*) FROM users")
        total = (await cursor.fetchone())[0]

        cursor = await db.execute('''
            SELECT u.first_name, u.username, COUNT(b.id) as bookings_count
            FROM users u
            LEFT JOIN bookings b ON u.user_id = b.user_id
            GROUP BY u.user_id
            ORDER BY bookings_count DESC
            LIMIT 10
        ''')
        top_users = await cursor.fetchall()

    text = f"👥 <b>Всего пользователей: {total}</b>\n\n"
    text += "🏆 <b>Топ-10 клиентов:</b>\n\n"
    for name, username, count in top_users:
        text += f"• {name} (@{username or 'нет'}) — {count} броней\n"

    await callback.message.edit_text(text, reply_markup=get_admin_menu(), parse_mode="HTML")
    await callback.answer()

@router.callback_query(F.data == "admin_broadcast")
async def admin_broadcast(callback: CallbackQuery, state: FSMContext):
    if callback.from_user.id != ADMIN_ID:
        return await callback.answer("⛔ Доступ запрещён!", show_alert=True)
    await state.set_state(AdminStates.waiting_message)
    await callback.message.edit_text(
        "📢 <b>Рассылка</b>\n\nОтправьте сообщение, которое будет разослано всем пользователям бота:",
        parse_mode="HTML"
    )
    await callback.answer()

@router.message(AdminStates.waiting_message)
async def process_broadcast(message: Message, state: FSMContext):
    if message.from_user.id != ADMIN_ID:
        return
    await state.clear()

    async with aiosqlite.connect(DB_NAME) as db:
        cursor = await db.execute("SELECT user_id FROM users")
        users = await cursor.fetchall()

    sent = 0
    failed = 0
    for (user_id,) in users:
        try:
            await message.bot.send_message(user_id, message.text, parse_mode="HTML")
            sent += 1
        except Exception:
            failed += 1
        await asyncio.sleep(0.05)  # задержка чтобы не получить бан

    await message.answer(
        f"✅ Рассылка завершена!\n\n"
        f"📤 Отправлено: {sent}\n"
        f"❌ Ошибок: {failed}",
        reply_markup=get_admin_menu()
    )

# ================== ЗАПУСК ==================
async def main():
    await init_db()
    bot = Bot(token=BOT_TOKEN)
    dp = Dispatcher(storage=MemoryStorage())
    dp.include_router(router)
    logger.info("Бот запущен и ждёт подключений...")
    await dp.start_polling(bot, skip_updates=True)

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nБот остановлен.")