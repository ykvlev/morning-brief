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
    'empty': 'Сверить склад и срок поставки.',
    'waste': 'Сверить атрибуцию заказов и ставки.',
    'low': 'Уточнить дату поставки.',
    'ads': 'Сравнить ставки с маржой товара.',
    'drop': 'Сверить цену и показы карточки.',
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


# У каждой группы свой набор проверяемых гипотез и своя тема действия.
# Первая гипотеза и базовое действие используются при отказе модели.
RISKS = {
    'empty': (
        'Нулевой остаток может ограничить новые заказы',
        'Товар может быть доступен на другом складе'),
    'waste': (
        'Заказы могли попасть в отчёт с задержкой',
        'Переходы по рекламе могли не привести к покупкам'),
    'low': (
        'Запаса может не хватить до следующей поставки',
        'Часть остатка может быть в резерве'),
    'ads': (
        'Расходы на продвижение могут снижать маржу',
        'Часть запросов может приводить дорогие клики'),
    'drop': (
        'Карточка могла получить меньше показов',
        'Покупатели могли реже оформлять заказ после просмотра'),
}
TOPICS = {
    'empty': r'склад|остат|налич|доступ|постав|запас|пополн',
    'low': r'постав|запас|резерв|пополн|пути|отгруз|прибыт',
    'waste': r'уч[её]т|отч[её]т|атрибуц|клик|реклам|задерж|конвер|переход',
    'ads': r'реклам|расход|ставк|запрос|марж|клик|кампан|дрр',
    'drop': r'цен|показ|карточ|выдач|видим|конвер|трафик|спрос|просмотр',
}
TASKS = {'empty':'наличие на складах', 'waste':'рекламу без выручки',
         'low':'срок пополнения', 'ads':'расходы на рекламу', 'drop':'видимость карточки'}


def risks(item):
    key = item['main']
    if key == 'empty' and 'drop' in item['signals']:
        return ('Товар мог закончиться до конца дня и ограничить продажи', RISKS[key][1])
    if key == 'low' and 'ads' in item['signals']:
        return ('Реклама может ускорить расход небольшого запаса', RISKS[key][0])
    return RISKS[key]


def schema(cases):
    def obj(fields):
        return dict(type='object', properties=fields, required=list(fields), additionalProperties=False)
    return obj({'items': obj({
        key: obj(dict(rank=dict(type='integer', minimum=1, maximum=len(cases)),
                      why=dict(type='string', enum=list(risks(item))),
                      action=dict(type='string')))
        for key, item in cases.items()})})


def clean_action(value):
    if not isinstance(value, str):
        return ''
    text = ' '.join(value.strip(' .').split())
    if not re.fullmatch(r'[А-Яа-яЁё -]{12,100}', text) or len(text.split()) < 3:
        return ''
    if not re.match(r'^(проверить|сверить|сравнить|уточнить|оценить|посмотреть|сопоставить|'
                    r'изучить|проанализировать|выяснить|проследить|запросить) ', text, re.I):
        return ''
    if re.search(r'убыт|гарант|отключ|останов|повыс|увелич|сниз|изменить|закупи|закажи|'
                 r'парол|токен|перевести|удалить|миллион|тысяч|процент|выручк.{0,12}высок|'
                 r'высок.{0,10}выручк|эффектив$| (и|с|по|в|на|для|из|от|к|или)$', text, re.I):
        return ''
    return text[0].upper() + text[1:]


def apply_rows(cases, rows):
    actions = [clean_action(row.get('action')).lower() if isinstance(row, dict) else ''
               for row in rows.values()]
    accepted = 0
    for key, item in cases.items():
        row = rows[key]
        if not isinstance(row, dict) or set(row) != {'rank', 'why', 'action'}:
            continue
        rank, why, action = row['rank'], row['why'], clean_action(row['action'])
        if type(rank) != int or not 1 <= rank <= len(cases):
            continue
        if why not in risks(item) or not action or actions.count(action.lower()) > 1:
            continue
        if not re.search(TOPICS[item['main']], action, re.I):
            continue
        if item['main'] in ('drop', 'waste', 'ads') and re.search('склад|поставк|остатк', action, re.I):
            continue
        item.update(rank=rank, why=why, action=action+'.', ai=True)
        accepted += 1
    return accepted


def advise(items, model):
    top = [i for i in items if i['main']][:5]
    if not model or not top:
        return 'Правила'
    cases = {f'p{n}': item for n, item in enumerate(top, 1)}
    context = {'выручка магазина': sum(i['revenue'] for i in items),
               'реклама магазина': sum(i['ads'] for i in items),
               'всего товаров': len(items),
               'к проверке': sum(bool(i['main']) for i in items)}
    for key, i in cases.items():
        context[key] = {'тема': TASKS[i['main']], 'варианты': risks(i),
                        'сигналы': list(i['signals'].values()), 'заказы': i['orders'],
                        'остаток': i['stock'], 'выручка': i['revenue'], 'реклама': i['ads']}
    try:
        prompt = (ROOT / 'prompt.txt').read_text(encoding='utf8')
        response = post('http://127.0.0.1:11434/api/chat', {
            'model': model, 'stream': False, 'format': schema(cases),
            'options': {'temperature': 0, 'num_predict': 900},
            'messages': [{'role': 'system', 'content': prompt},
                         {'role': 'user', 'content': json.dumps(context, ensure_ascii=False)}]
        }, 120)
        data = json.loads(response['message']['content'])
        rows = data['items']
        if (set(data) != {'items'} or not isinstance(rows, dict)
                or rows.keys() != cases.keys()):
            raise ValueError
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        return 'Правила · ответ Ollama недоступен или отклонён'

    accepted = apply_rows(cases, rows)
    if not accepted:
        return 'Правила · рекомендации Ollama не прошли проверку'
    return f'Ollama · {model} · принято {accepted}/{len(top)}'


def compose(day, items, model=None):
    items.sort(key=priority)
    flagged = [i for i in items if i['main']]
    for n, item in enumerate(flagged, 1):
        item.update(rank=n, why=risks(item)[0] if model else '', ai=False, action=ACTIONS[item['main']])
    mode = advise(items, model)
    # Отсутствие товара всегда срочнее остальных сигналов. При равенстве сохраняем порядок.
    flagged[:5] = sorted(flagged[:5], key=lambda i: (i['main'] != 'empty', i['rank']))
    items[:] = flagged + [i for i in items if not i['main']]
    rev = sum(i['revenue'] for i in items)
    ads = sum(i['ads'] for i in items)
    ratio = f'{100*ads/rev:.1f}%' if rev else 'нет выручки'
    lines = [f'Магазин · {day:%d.%m.%Y}   |   Проверить {len(flagged)} из {len(items)}'
             f'\nВыручка {rev} ₽ · Реклама {ads} ₽ · ДРР {ratio}']
    if model and flagged:
        tasks = list(dict.fromkeys(TASKS[i['main']] for i in flagged[:5]))
        plan = 'Сначала проверить ' + tasks[0]
        if len(tasks) > 1:
            plan += ', затем ' + tasks[1]
        lines.append(plan + '.')
    for n, i in enumerate(flagged[:5], 1):
        facts = ', '.join(i['signals'].values()).rstrip('.')
        label = 'Гипотеза ИИ' if i['ai'] else 'Гипотеза по правилам'
        why = f"\n{label} · {i['why']}." if i['why'] else ''
        lines.append(f"{n}. {i['name']} · {i['sku']} — {facts}.{why}\n→ {i['action']}")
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
