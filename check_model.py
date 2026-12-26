"""Живое сравнение двух сводок без отправки в Telegram."""
import re
import sys
import time

import brief


def facts(text):
    return sorted(re.sub(r'^\d+\. ', '', line) for line in text.splitlines()
                  if re.match(r'^\d+\. |^Выручка |^Магазин · ', line))


def main():
    days, items = brief.load(brief.ROOT / 'shop.csv')
    base, _ = brief.compose(days[-1], items)
    model = sys.argv[1] if len(sys.argv) > 1 else 'qwen2.5:1.5b'
    start = time.monotonic()
    text, mode = brief.compose(days[-1], items, model)
    print(mode, f'· {time.monotonic()-start:.1f} с')
    if not mode.startswith('Ollama'):
        raise SystemExit('Проверка модели не прошла. Проверьте ollama list и запуск сервера.')
    if facts(base) != facts(text):
        raise SystemExit('Показатели расходятся')
    print(text)
    print('Состав товаров и расчётные строки совпали. Гипотезы требуют проверки.')


if __name__ == '__main__':
    main()
