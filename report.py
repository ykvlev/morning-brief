"""Локальный отчёт без скриптов и внешних ресурсов."""
from html import escape
from statistics import mean

STYLE = """
*{box-sizing:border-box}body{margin:0 auto;padding:36px 5%;max-width:1180px;background:#f6f6f0;color:#142e2a;font:16px/1.5 system-ui}
header,summary,section,nav{display:flex;align-items:center;justify-content:space-between;gap:14px}
header{border-bottom:1px solid #bacac2;padding-bottom:16px;font-weight:650}
h1{font-size:clamp(34px,5vw,62px);letter-spacing:-.05em;line-height:1.04;margin:36px 0 24px}
h2{font-size:19px}section{align-items:flex-start}article{width:60%}aside{width:38%;padding:22px;background:#133e36;color:white;border-radius:16px}
aside b{color:#d2f887}pre{white-space:pre-wrap;font:15px/1.45 system-ui;margin-bottom:0}
nav{margin:0 0 26px;flex-wrap:wrap}strong{display:block;font-size:26px;letter-spacing:-.04em}
summary{cursor:pointer;padding:15px 0}summary:hover{color:#027661}details{border-top:1px solid #c9d4cd}
summary b{flex:1}small{font-size:12px;color:#57746a}em{font:600 13px system-ui;color:#a33d1b}
p{font-size:14px}footer{margin-top:24px;color:#57746a}
@media(max-width:780px){section{flex-direction:column}article,aside{width:100%}summary{gap:7px;flex-wrap:wrap}}
"""


def detail(i, days):
    labels = {'empty':'Нет товара', 'waste':'Расход без выручки', 'low':'Мало запаса',
              'ads':'Высокая ДРР', 'drop':'Спад заказов'}
    badge = f"<em>{labels[i['main']]}</em>" if i['main'] else '<small>В норме</small>'
    q = i['orders']
    history = ' → '.join(f'{d:%d.%m} · {v}' for d, v in zip(days, q))
    ratio = 'нет выручки' if not i['revenue'] else f"{i['ratio']:.2f}%"
    cover = 'нет продаж' if not mean(q) else f"{i['cover']:.2f} дн."
    facts = ' · '.join(i['signals'].values())
    return f"""<details><summary><b>{escape(i['name'])} <small>{i['sku']}</small></b>
    {badge} <span>＋</span></summary>
    <p>Заказы по дням &nbsp; {history}</p>
    <p>ДРР &nbsp; {i['ads']} ₽ / {i['revenue']} ₽ → {ratio}<br>
    Запас &nbsp; {i['stock']} шт. при {mean(q):.2f} шт./день → {cover}</p>
    <p>{facts}</p>{"<p>"+("Гипотеза ИИ" if i["ai"] else "Гипотеза по правилам")+" · "+escape(i["why"])+".</p>" if i.get("why") else ""}<p><b>{escape(i.get('action','Пороговые значения не нарушены.'))}</b></p></details>"""


def render(days, items, text, mode):
    rev = sum(i['revenue'] for i in items)
    ads = sum(i['ads'] for i in items)
    ratio = f'{100*ads/rev:.1f}%' if rev else '—'
    count = sum(bool(i['main']) for i in items)
    cards = ''.join(detail(i, days) for i in items)
    return f"""<!doctype html><html lang="ru"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>Сводка · {days[-1]}</title><style>{STYLE}</style>
    <header><span>◒ &nbsp; MORNING BRIEF</span>{days[0]:%d.%m} — {days[-1]:%d.%m.%Y}</header>
    <h1>Утро магазина</h1>
    <nav><div>Выручка за {days[-1]:%d.%m}<strong>{format(rev, ',').replace(',', ' ')} ₽</strong></div>
    <div>Реклама<strong>{format(ads, ',').replace(',', ' ')} ₽</strong></div><div>ДРР магазина<strong>{ratio}</strong></div>
    <div>Проверить<strong>{count} из {len(items)}</strong></div></nav>
    <section><article><h2>Расчёты по товарам</h2><p>Нажмите на товар, чтобы проверить цифры.</p>
    {cards}</article><aside><b>Текст для Telegram</b><pre>{escape(text)}</pre></aside></section>
    <footer>Выбор действий · {escape(mode)} &nbsp; / &nbsp; ДРР — доля рекламных расходов в выручке.</footer>
    </html>"""
