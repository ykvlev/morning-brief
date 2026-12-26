"""Morning Brief · один файл CSV, один закрытый день, одно сообщение."""
import argparse
import csv
import json
import os
import re
from time import sleep
from urllib.error import HTTPError
from collections import defaultdict
from datetime import date
from getpass import getpass
from pathlib import Path
from statistics import mean
from urllib.request import Request, urlopen

from report import render

ROOT = Path(__file__).resolve().parent
LIMIT, COVER, DROP, MIN_BASE = 15, 7, 30, 5
ACTIONS = {
    'empty': ['Сверить склад и срок поставки.', 'Проверить наличие на других складах.'],
    'waste': ['Сверить атрибуцию заказов и ставки.', 'Проверить задержку отчёта и клики.'],
    'low': ['Уточнить дату поставки.', 'Проверить резерв и товар в пути.'],
    'ads': ['Сравнить ставки с маржой товара.', 'Проверить расходы по запросам.'],
    'drop': ['Сверить цену и показы карточки.', 'Проверить видимость и конверсию.'],
}


def load(path):
    history = defaultdict(dict)
    with path.open(encoding='utf-8-sig', newline='') as f:
        reader = csv.reader(f, strict=True)
        if next(reader, []) != 'date sku name orders revenue ads stock'.split():
            raise ValueError('Проверьте заголовок и разделитель CSV по shop.csv')
        for n, row in enumerate(reader, 2):
            try:
                raw, sku, name, q, rev, ads, stock = row
                day = date.fromisoformat(raw)
                values = tuple(map(int, (q, rev, ads, stock)))
                if not re.fullmatch(r'[A-Za-z0-9_-]{1,24}', sku) or not re.fullmatch(
                        r'[\w .-]{1,32}', name) or not name.strip():
                    raise ValueError
                if min(values) < 0 or max(values) > 10**12 or day in history[sku]:
                    raise ValueError
                history[sku][day] = (name, *values)
            except ValueError:
                raise ValueError(f'Строка {n}: проверьте поля и дубли даты + SKU') from None
    days = sorted({d for item in history.values() for d in item})
    if len(days) not in (2, 3) or (days[-1] - days[0]).days != len(days)-1:
        raise ValueError('Нужны два или три последовательных дня')
    for sku, item in history.items():
        if sorted(item) != days or len({v[0] for v in item.values()}) != 1:
            raise ValueError(f'{sku}: пропущен день или изменилось название')
    return days, [analyse(k, [v[d] for d in days]) for k, v in sorted(history.items())]


def analyse(sku, rows):
    name, q, rev, ads, stock = rows[-1]
    orders = [r[1] for r in rows]
    base = mean(orders[:-1])
    speed = mean(orders)
    cover = stock / speed if speed else None
    ratio = 100 * ads / rev if rev else None
    signals = {}
    if not stock:
        signals['empty'] = 'нет на складе'
    if ads and not rev:
        signals['waste'] = f'реклама {ads} ₽ при нулевой выручке'
    if stock and cover is not None and cover < COVER:
        signals['low'] = f'{stock} шт. ≈ {cover:.1f} дн.'
    if ratio is not None and ratio > LIMIT:
        signals['ads'] = f'ДРР {ratio:.1f}%'
    if base >= MIN_BASE and q * 100 <= base * (100 - DROP):
        signals['drop'] = f'заказы {q} против {base:g} в среднем (−{100*(1-q/base):.0f}%)'
    return dict(sku=sku, name=name, orders=orders, revenue=rev, ads=ads, stock=stock,
                cover=cover, ratio=ratio, signals=signals, main=next(iter(signals), None))


def priority(item):
    key = item['main']
    return (list(ACTIONS).index(key) if key else len(ACTIONS),
            item['cover'] if key == 'low' else -item['ads'], item['sku'])


def post(url, payload, timeout=12):
    req = Request(url, json.dumps(payload).encode(), {'Content-Type': 'application/json'})
    with urlopen(req, timeout=timeout) as response:
        return json.load(response)


def choose(items, model):
    """Модель видит только факты и два допустимых действия на позицию."""
    fallback = [0] * len(items)
    if not model or not items:
        return fallback, 'Правила'
    cases = [dict(facts=list(i['signals'].values()), actions=ACTIONS[i['main']]) for i in items]
    prompt = (ROOT / 'prompt.txt').read_text(encoding='utf8')
    try:
        result = post('http://127.0.0.1:11434/api/chat', {
            'model': model, 'stream': False, 'format': 'json', 'options': {'temperature': 0},
            'messages': [{'role': 'system', 'content': prompt},
                         {'role': 'user', 'content': json.dumps(cases, ensure_ascii=False)}]
        }, 20)
        data = json.loads(result['message']['content'])
        picks = data['choices']
        if (set(data) == {'choices'} and isinstance(picks, list) and len(picks) == len(items)
                and all(type(x) is int and x in (0, 1) for x in picks)):
            return picks, 'Ollama'
    except (OSError, ValueError, TypeError, KeyError):
        pass
    return fallback, 'Правила · ответ Ollama недоступен или отклонён'


def compose(day, items, model=None):
    flagged = [i for i in items if i['main']]
    picks, mode = choose(flagged[:5], model)
    lines = [f'Магазин · {day:%d.%m.%Y}   |   Проверить {len(flagged)} из {len(items)}']
    for n, i in enumerate(flagged):
        i['action'] = ACTIONS[i['main']][picks[n] if n < 5 else 0]
        if n < 5:
            facts = ', '.join(i['signals'].values()).rstrip('.')
            lines.append(f"{n+1}. {i['name']} · {i['sku']} — {facts}.\n→ {i['action']}")
    if len(flagged) > 5:
        lines.append(f'Ещё {len(flagged)-5} поз. в локальном отчёте.')
    if not flagged:
        lines.append('По заданным порогам отклонений нет.')
    return '\n\n'.join(lines), mode


def find_chat(url):
    username = post(url+'getMe', {})['result']['username']
    code = os.urandom(3).hex()
    input(f'Откройте https://t.me/{username} и отправьте в личку только {code}\n'
          'После отправки нажмите Enter. Поиск может занять около 30 секунд. ')
    for attempt in range(16):
        if attempt:
            sleep(2)
        updates = post(url+'getUpdates', {'limit': 100, 'timeout': 0})['result']
        chats = {m['chat']['id'] for u in updates for m in [u.get('message', {})]
                 if m.get('text', '').strip().lower() == code and m['chat']['type'] == 'private'}
        if len(chats) > 1:
            raise ValueError('Код найден в разных чатах. Перезапустите и используйте новый код.')
        if chats:
            return chats.pop()
        if len(updates) == 100:
            raise ValueError('Очередь заполнена. Укажите TELEGRAM_CHAT_ID или используйте отдельного бота.')
    raise ValueError(f'Код не найден у @{username}. Проверьте адрес и повторите с новым кодом.')


def telegram(text):
    token = os.getenv('TELEGRAM_BOT_TOKEN') or getpass('Токен бота (скрыт): ').strip()
    if not re.fullmatch(r'\d+:[\w-]+', token):
        raise ValueError('Проверьте формат токена')
    url = f'https://api.telegram.org/bot{token}/'
    chat = os.getenv('TELEGRAM_CHAT_ID')
    if not chat:
        try:
            chat = find_chat(url)
        except HTTPError as error:
            if error.code in (401, 404):
                raise ValueError('Telegram не принял токен. Проверьте его в BotFather.') from None
            if error.code == 409:
                raise ValueError('Конфликт с другим подключением. Укажите TELEGRAM_CHAT_ID.') from None
            raise
        if input(f'Отправить в личный чат {chat}? [да/нет] ').strip().lower() != 'да':
            return 'Отменено'
    data = post(url+'sendMessage', {'chat_id': chat, 'text': text})
    if data.get('ok') is True and data.get('result', {}).get('message_id'):
        return 'Telegram подтвердил отправку'
    raise RuntimeError


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('csv', nargs='?', type=Path, default=ROOT/'shop.csv')
    parser.add_argument('--send', action='store_true', help='Отправить в Telegram')
    parser.add_argument('--model', help='Имя локальной модели Ollama')
    args = parser.parse_args()
    days, items = load(args.csv)
    items.sort(key=priority)
    text, mode = compose(days[-1], items, args.model)
    out = ROOT/'reports'
    out.mkdir(exist_ok=True)
    file = out/f'{days[-1]}.html'
    file.write_text(render(days, items, text, mode), encoding='utf8')
    print(text, f'\n\n{mode} · {file}')
    if args.send:
        try:
            print(telegram(text))
        except (OSError, KeyError, TypeError, RuntimeError, json.JSONDecodeError):
            raise SystemExit('Нет подтверждения Telegram. Проверьте чат, сеть и настройки бота.')


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError, csv.Error) as error:
        raise SystemExit(str(error))
